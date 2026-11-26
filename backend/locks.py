"""行锁与争用痕（嵌进发布/熔断主写路径）。"""
from __future__ import annotations

import time
import uuid

from fastapi import APIRouter, Header, HTTPException

from auth import current_user
from db import connect
from kindgate import GateRejected

router = APIRouter(prefix="/api/locks", tags=["locks"])
TTL = 20.0
GATE_TTL = 20.0


def acquire(conn, key: str, holder: str) -> None:
    now = time.time()
    row = conn.execute("SELECT * FROM row_locks WHERE lock_key=?", (key,)).fetchone()
    if row and row["expires_at"] > now and row["holder"] != holder:
        conn.execute(
            "INSERT INTO contention_marks(lock_key, loser, winner, created_at) VALUES(?,?,?,?)",
            (key, holder, row["holder"], now),
        )
        conn.commit()
        raise HTTPException(409, detail="发布锁争用，请稍后重试")
    conn.execute(
        "INSERT INTO row_locks(lock_key, holder, expires_at) VALUES(?,?,?) "
        "ON CONFLICT(lock_key) DO UPDATE SET holder=excluded.holder, expires_at=excluded.expires_at",
        (key, holder, now + TTL),
    )


def release(conn, key: str, holder: str) -> None:
    conn.execute("DELETE FROM row_locks WHERE lock_key=? AND holder=?", (key, holder))


def new_gate_holder(actor: str) -> str:
    """每次写请求唯一 holder：同一账号并发双击也不能被当成可重入而双成。"""
    return f"{actor}:{uuid.uuid4().hex[:10]}"


def acquire_gate_lock(key: str, holder: str, actor: str | None = None) -> None:
    """对比放行写口互斥（try-lock，败方立即 409，不排队）。

    互斥/争用段使用**专用短连接**，与业务写连接完全分开：
      1. 专用连接 ``BEGIN IMMEDIATE`` 串行化 check-then-upsert；
      2. 忙锁：在同一立即事务内写 contention_marks 并提交（争用痕独立于业务事务，
         业务连接回滚也抹不掉），随后抛 GateRejected(409)；
      3. 空闲/过期/同 holder：upsert 锁行后立即提交关闭，锁行对所有连接可见，
         胜者随后才在业务连接上写正式标记 —— 不跨临界段持有 SQLite 写事务。
    """
    now = time.time()
    lock_conn = connect()
    try:
        lock_conn.execute("BEGIN IMMEDIATE")
        row = lock_conn.execute(
            "SELECT holder, expires_at FROM row_locks WHERE lock_key=?", (key,)
        ).fetchone()
        if row and row["expires_at"] > now and row["holder"] != holder:
            lock_conn.execute(
                "INSERT INTO contention_marks(lock_key, loser, winner, created_at) "
                "VALUES(?,?,?,?)",
                (key, actor or holder, row["holder"], now),
            )
            lock_conn.commit()  # 争用痕独立落盘
            raise GateRejected(
                409,
                "compare_gate_lock_busy",
                "对比放行写口互斥中：败方不标记成功，只记录争用",
                {"lock_key": key, "winner": row["holder"], "loser": actor or holder},
            )
        lock_conn.execute(
            "INSERT INTO row_locks(lock_key, holder, expires_at) VALUES(?,?,?) "
            "ON CONFLICT(lock_key) DO UPDATE SET holder=excluded.holder, expires_at=excluded.expires_at",
            (key, holder, now + GATE_TTL),
        )
        lock_conn.commit()  # 锁行立即对败方可见
    finally:
        lock_conn.close()


def release_gate_lock(key: str, holder: str) -> None:
    """胜者释放自己的互斥行（专用连接，按唯一 holder 精确删除）。"""
    release_conn = connect()
    try:
        release_conn.execute(
            "DELETE FROM row_locks WHERE lock_key=? AND holder=?", (key, holder)
        )
        release_conn.commit()
    finally:
        release_conn.close()


@router.get("/contention")
def list_contention(authorization: str | None = Header(default=None), limit: int = 40):
    current_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM contention_marks ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return {"items": [dict(r) for r in rows]}
