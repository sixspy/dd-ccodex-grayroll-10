"""正式规则 vs 影子草案对比；grayroll-10 起承载跨风险级 kind 一致性裁决与对比放行写口。

写路径口径（本切口择甲，不与乙混用）：
  POST /api/compare/gate(/kind-gate)
    - kind 一致：写且仅写一条正式放行标记 compare_gate_marks；
    - kind 混用：400 拒绝，正式放行标记零增（不写影子放行草案）；
  写口受 compare-kind-gate:{flag_id} 行锁互斥，并发决斗败方 409、只记争用。
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from audit_svc import write_audit, write_history
from auth import current_user, require_writer
from db import connect
from kindgate import GateRejected, gate_lock_key, gate_verdict, kind_consistency
from locks import acquire_gate_lock, new_gate_holder, release_gate_lock
from validators import require_int

router = APIRouter(prefix="/api/compare", tags=["compare"])

# 测试/争用演练注入点：胜者提交锁行后、写正式标记前调用。
# 生产运行恒为 None（_run_gate_barrier 直接跳过），不改变任何写语义。
_gate_barrier = None


def _run_gate_barrier(key: str) -> None:
    barrier = _gate_barrier
    if callable(barrier):
        barrier(key)


class GateIn(BaseModel):
    flag_id: int
    env_id: int | None = None
    summary: str = ""


@router.get("/flag/{flag_id}/env/{env_id}")
def compare_flag_env(flag_id: int, env_id: int, authorization: str | None = Header(default=None)):
    current_user(authorization)
    fid = require_int(flag_id, "开关", 1)
    eid = require_int(env_id, "环境", 1)
    with connect() as conn:
        fl = conn.execute("SELECT id, key, title, status FROM flags WHERE id=?", (fid,)).fetchone()
        env = conn.execute("SELECT id, code, title FROM environments WHERE id=?", (eid,)).fetchone()
        if not fl or not env:
            raise HTTPException(404, detail="开关或环境不存在")
        official = conn.execute(
            "SELECT * FROM flag_rules WHERE flag_id=? AND env_id=? AND official=1", (fid, eid)
        ).fetchone()
        rule_shadows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM rule_shadows WHERE flag_id=? AND env_id=? AND status='open' ORDER BY id DESC",
                (fid, eid),
            ).fetchall()
        ]
        release_shadows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM release_shadows WHERE flag_id=? AND env_id=? AND status='open' ORDER BY id DESC",
                (fid, eid),
            ).fetchall()
        ]
        kill_shadows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM kill_shadows WHERE flag_id=? AND env_id=? AND status='open' ORDER BY id DESC",
                (fid, eid),
            ).fetchall()
        ]
        recent_releases = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM releases WHERE flag_id=? AND env_id=? AND official=1 ORDER BY id DESC LIMIT 5",
                (fid, eid),
            ).fetchall()
        ]
        kind_gate = gate_verdict(conn, fid, eid)
    diffs = []
    if official and release_shadows:
        sh = release_shadows[0]
        for field in ("kind", "percent", "cohort_id"):
            if official[field] != sh.get(field):
                diffs.append({"field": field, "official": official[field], "shadow": sh.get(field)})
    return {
        "flag": dict(fl),
        "env": dict(env),
        "official_rule": dict(official) if official else None,
        "open_rule_shadows": rule_shadows,
        "open_release_shadows": release_shadows,
        "open_kill_shadows": kill_shadows,
        "recent_releases": recent_releases,
        "diffs": diffs,
        "has_pending_shadow": bool(rule_shadows or release_shadows or kill_shadows),
        # grayroll-10：跨风险级 kind 一致性 + 联查后的放行裁决
        "kind_gate": kind_gate,
        "releasable": kind_gate["releasable"],
        "kind_mixed": kind_gate["kind_mixed"],
        "kind_consistent": kind_gate["kind_consistent"],
    }


@router.get("/matrix")
def compare_matrix(authorization: str | None = Header(default=None)):
    current_user(authorization)
    with connect() as conn:
        flags = [dict(r) for r in conn.execute("SELECT id, key, status FROM flags ORDER BY id").fetchall()]
        envs = [dict(r) for r in conn.execute("SELECT id, code, risk_level FROM environments ORDER BY risk_level").fetchall()]
        rules = {
            (r["flag_id"], r["env_id"]): dict(r)
            for r in conn.execute("SELECT * FROM flag_rules WHERE official=1").fetchall()
        }
        matrix = []
        for f in flags:
            gate = kind_consistency(conn, f["id"])
            row = {
                "flag_id": f["id"],
                "flag_key": f["key"],
                "status": f["status"],
                "cells": [],
                # grayroll-10 裁决字段：混用必须 releasable=False，杜绝无裁决假绿
                "kinds": gate["kinds"],
                "kind_mixed": gate["kind_mixed"],
                "mixed": gate["kind_mixed"],
                "kind_consistent": gate["kind_consistent"],
                "consistent": gate["kind_consistent"],
                "releasable": gate["releasable"],
                "can_release": gate["releasable"],
                "blocked": gate["blocked"],
                "reason": gate["reason"],
                "kind_conflicts": gate["kind_conflicts"],
            }
            for e in envs:
                rule = rules.get((f["id"], e["id"]))
                row["cells"].append(
                    {
                        "env_id": e["id"],
                        "env_code": e["code"],
                        "risk_level": e["risk_level"],
                        "has_rule": rule is not None,
                        "percent": rule["percent"] if rule else None,
                        "version": rule["version"] if rule else None,
                        "kind": rule["kind"] if rule else None,
                    }
                )
            matrix.append(row)
    return {"envs": envs, "matrix": matrix}


@router.get("/gate")
def get_compare_gate(
    flag_id: int,
    env_id: int | None = None,
    authorization: str | None = Header(default=None),
):
    """读取放行裁决：标记有效性由 flag_rules 实时 kind 联查决定。"""
    current_user(authorization)
    fid = require_int(flag_id, "开关", 1)
    with connect() as conn:
        verdict = gate_verdict(conn, fid, env_id)
        marks = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM compare_gate_marks WHERE flag_id=? ORDER BY id DESC LIMIT 10",
                (fid,),
            ).fetchall()
        ]
    return {"flag_id": fid, "env_id": env_id, "marks": marks, **verdict}


@router.post("/gate")
@router.post("/kind-gate")
def write_compare_gate(body: GateIn, authorization: str | None = Header(default=None)):
    """对比放行写口（甲路径）。

    一致 -> 同事务写正式放行标记；混用 -> GateRejected(400)，compare_gate_marks 零增。
    并发同键请求由 acquire_gate_lock 互斥，败方 409 且只留 contention_marks。
    /kind-gate 是同一写口的兼容别名，共用同一把锁与同一张正式标记表，不是第三路。
    """
    user = current_user(authorization)
    require_writer(user)
    fid = require_int(body.flag_id, "开关", 1)
    eid = body.env_id
    if eid is not None:
        eid = require_int(eid, "环境", 1)
    summary = (body.summary or "").strip()[:200]

    key = gate_lock_key(fid, eid)
    holder = new_gate_holder(user["username"])
    with connect() as conn:
        # 互斥段走专用短连接；抛 GateRejected(409) 时败方不会进入任何正式写入
        acquire_gate_lock(key, holder, actor=user["username"])
        try:
            # 决斗屏障：此刻锁行已提交、holder 唯一，败方必看到互斥
            _run_gate_barrier(key)

            fl = conn.execute("SELECT id, key, status FROM flags WHERE id=?", (fid,)).fetchone()
            if not fl:
                raise HTTPException(404, detail="开关不存在")
            if eid is not None and not conn.execute(
                "SELECT 1 FROM environments WHERE id=?", (eid,)
            ).fetchone():
                raise HTTPException(404, detail="环境不存在")

            verdict = gate_verdict(conn, fid, eid)
            if not verdict["releasable"]:
                # 甲路径：只写审计/历史（不是放行标记），正式放行标记零增
                write_audit(
                    conn, user["username"], "compare_gate_blocked", "compare_gate", fid,
                    f"reason={verdict['reason']} kinds={verdict['kinds']} key={key}",
                )
                write_history(
                    conn, user["username"], "compare_gate_blocked",
                    f"跨风险级 kind 混用/缺失，拒写放行标记 kinds={verdict['kinds']}",
                    flag_id=fid, env_id=eid,
                )
                conn.commit()
                raise GateRejected(
                    400,
                    "kind_mixed_blocked",
                    "跨风险级环境 kind 不一致，对比不可放行，已拒写正式放行标记（甲路径零增）",
                    verdict | {"lock_key": key},
                )

            now = time.time()
            cur = conn.execute(
                "INSERT INTO compare_gate_marks"
                "(flag_id, env_id, verdict, releasable, kind, kind_count, summary, created_at, created_by) "
                "VALUES(?,?, 'pass', 1, ?, ?, ?, ?, ?)",
                (fid, eid, verdict["kind"], verdict["kind_count"], summary, now, user["username"]),
            )
            mark_id = cur.lastrowid
            write_audit(
                conn, user["username"], "compare_gate_pass", "compare_gate_mark", mark_id,
                f"flag={fid} kind={verdict['kind']} key={key}",
            )
            write_history(
                conn, user["username"], "compare_gate_pass",
                f"对比放行标记 #{mark_id} kind={verdict['kind']}（甲路径正式写入）",
                flag_id=fid, env_id=eid,
            )
            conn.commit()
            final_verdict = gate_verdict(conn, fid, eid)
            return {
                "ok": True,
                "mode": "official",
                "path": "甲",
                "path_code": "A",
                "verdict": "pass",
                "releasable": True,
                "can_release": True,
                "blocked": False,
                "mark_id": mark_id,
                "id": mark_id,
                "kind": verdict["kind"],
                "lock_key": key,
                "gate": final_verdict,
            }
        finally:
            release_gate_lock(key, holder)
            conn.commit()
