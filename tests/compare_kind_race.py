"""争用红测（grayroll-10）：并发双请求 duel_compare_kind_gate 争「对比放行写口互斥」。

验收口径：
  - 两路并发请求（同一正式写口的 /api/compare/gate 与别名 /api/compare/kind-gate，
    同一把 compare-kind-gate:{flag_id} 互斥锁）不得无锁双成；
  - 恰有一个胜者写 1 条正式放行标记；败方必须 409、禁止标成功，只记 contention_marks；
  - 败方零正式改（正式标记总 delta 恰为 1）。

为了让并发碰撞确定可复现（不依赖调度运气），决斗通过 compare_svc._gate_barrier
在胜者「已提交锁行、尚未写标记」处设屏障，确认持锁后再放败方请求进来。

运行：
  python -m pytest tests/compare_kind_race.py -q
"""
from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app import app
from db import connect, init_db

PROD = 3
STAGING = 2


def _new_aligned_flag() -> int:
    init_db()
    key = f"qa.race.{uuid.uuid4().hex[:10]}"
    now = time.time()
    with connect() as conn:
        fid = conn.execute(
            "INSERT INTO flags(key, title, description, owner, status, created_at) "
            "VALUES(?,?,?,?,?,?)",
            (key, key, "compare-kind-race", "admin", "active", now),
        ).lastrowid
        for eid in (STAGING, PROD):
            conn.execute(
                "INSERT INTO flag_rules(flag_id, env_id, kind, percent, cohort_id, version, official, updated_at) "
                "VALUES(?,?, 'percent', 10, NULL, 1, 1, ?)",
                (fid, eid, now),
            )
        conn.commit()
    return fid


def _table_exists(conn, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _marks(fid: int) -> int:
    with connect() as conn:
        if not _table_exists(conn, "compare_gate_marks"):
            return 0
        return conn.execute(
            "SELECT COUNT(*) c FROM compare_gate_marks WHERE flag_id=?", (fid,)
        ).fetchone()["c"]


def _cleanup(fid: int) -> None:
    key = f"compare-kind-gate:{fid}"
    with connect() as conn:
        for sql, args in (
            ("DELETE FROM compare_gate_marks WHERE flag_id=?", (fid,)),
            ("DELETE FROM contention_marks WHERE lock_key=?", (key,)),
            ("DELETE FROM row_locks WHERE lock_key=?", (key,)),
            ("DELETE FROM change_history WHERE flag_id=?", (fid,)),
            ("DELETE FROM audit_log WHERE entity LIKE 'compare_gate%' AND entity_id=?", (fid,)),
            ("DELETE FROM flag_rules WHERE flag_id=?", (fid,)),
            ("DELETE FROM flags WHERE id=?", (fid,)),
        ):
            try:
                conn.execute(sql, args)
            except Exception:
                pass
        conn.commit()


@pytest.fixture()
def aligned_flag():
    fid = _new_aligned_flag()
    yield fid
    _cleanup(fid)


def _admin_headers(client: TestClient) -> dict:
    token = client.post(
        "/api/login", json={"username": "admin", "password": "admin123"}
    ).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _safe_json(r):
    try:
        return r.json()
    except Exception:
        return None


def duel_compare_kind_gate(
    client: TestClient,
    headers: dict,
    flag_id: int,
    *,
    winner_path: str = "/api/compare/gate",
    loser_path: str = "/api/compare/kind-gate",
    hold_timeout: float = 5.0,
):
    """并发双请求决斗：先放胜者持锁入临界段，再放败方撞同一把互斥锁。

    返回结构化结果（双方 status/json、屏障是否真的进入、锁 key）。
    任何分支都保证释放屏障并还原 compare_svc._gate_barrier。
    """
    import compare_svc

    lock_key = f"compare-kind-gate:{flag_id}"
    entered = threading.Event()
    release = threading.Event()
    seen = {"key": None, "concurrent_entries": 0, "_n": 0}
    n_lock = threading.Lock()

    def barrier(key: str) -> None:
        with n_lock:
            seen["_n"] += 1
            seen["concurrent_entries"] = max(seen["concurrent_entries"], seen["_n"])
        seen["key"] = key
        entered.set()
        try:
            release.wait(timeout=hold_timeout)
        finally:
            with n_lock:
                seen["_n"] -= 1

    old_barrier = getattr(compare_svc, "_gate_barrier", None)
    compare_svc._gate_barrier = barrier
    outcomes: dict = {"lock_key": lock_key}

    def fire(path: str, tag: str):
        r = client.post(
            path,
            headers=headers,
            json={"flag_id": flag_id, "summary": f"duel-{tag}"},
        )
        return {"tag": tag, "path": path, "status_code": r.status_code,
                "json": _safe_json(r), "text": r.text}

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            fw = pool.submit(fire, winner_path, "winner")
            outcomes["barrier_entered"] = entered.wait(timeout=hold_timeout)
            fl = pool.submit(fire, loser_path, "loser")
            try:
                outcomes["loser"] = fl.result(timeout=10)
            except Exception as exc:  # noqa: BLE001
                outcomes["loser_error"] = repr(exc)
            release.set()
            try:
                outcomes["winner"] = fw.result(timeout=10)
            except Exception as exc:  # noqa: BLE001
                outcomes["winner_error"] = repr(exc)
    finally:
        release.set()
        compare_svc._gate_barrier = old_barrier

    outcomes["seen_key"] = seen["key"]
    outcomes["concurrent_entries"] = seen["concurrent_entries"]
    return outcomes


def test_duel_compare_kind_gate_loser_conflict_and_zero_formal_change(aligned_flag):
    before = _marks(aligned_flag)
    with TestClient(app) as client:
        h = _admin_headers(client)
        out = duel_compare_kind_gate(client, h, aligned_flag)

    # 未修复代码没有写口/没有持锁屏障：这里直接见红，而不是挂起
    assert out["barrier_entered"] is True, (
        "对比放行写口未进入持锁临界段（写口缺失或未加互斥），决斗无法判定互斥: "
        f"winner={out.get('winner')}"
    )
    assert out["seen_key"] == out["lock_key"]

    w = out.get("winner") or {}
    l = out.get("loser") or {}
    assert 200 <= w.get("status_code", 0) < 300, f"胜者应当写成功: {w}"
    assert l.get("status_code") == 409, f"败方必须 409 争用，禁止标成功: {l}"
    loser_body = l.get("json") or {}
    detail = loser_body.get("detail", loser_body)
    blob = detail if isinstance(detail, dict) else {}
    assert loser_body.get("ok", blob.get("ok", False)) is False, l
    assert blob.get("code") in (
        "compare_gate_lock_busy",
        "gate_lock_busy",
        "lock_busy",
    ) or "争用" in str(detail), l

    # 正式放行标记只 +1：胜者一条，败方零正式改
    after = _marks(aligned_flag)
    assert after - before == 1, f"无锁双成/败方也写了正式标记: {before} -> {after}"

    # 争用痕独立落 contention_marks，并经 /api/locks/contention 可查
    with connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM contention_marks WHERE lock_key=? ORDER BY id DESC",
                (out["lock_key"],),
            ).fetchall()
        ]
    assert rows, "败方只应记争用，但 contention_marks 没有记录"

    with TestClient(app) as client:
        h = _admin_headers(client)
        r = client.get("/api/locks/contention", headers=h)
        assert r.status_code == 200
        keys = {it["lock_key"] for it in r.json()["items"]}
        assert out["lock_key"] in keys


def test_same_admin_concurrent_double_submit_must_not_double_pass(aligned_flag):
    """同一账号并发双击也必须互斥（holder 不能只用用户名做可重入判定）。"""
    before = _marks(aligned_flag)
    with TestClient(app) as client:
        h = _admin_headers(client)
        out = duel_compare_kind_gate(client, h, aligned_flag)
    assert out["barrier_entered"] is True
    statuses = sorted(
        x.get("status_code") for x in (out.get("winner"), out.get("loser")) if x
    )
    assert statuses and statuses[-1] < 500
    ok = [s for s in statuses if s and 200 <= s < 300]
    assert len(ok) == 1, f"同账号并发出现双成: {statuses} / {out}"
    assert _marks(aligned_flag) - before == 1
