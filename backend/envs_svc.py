"""环境目录。"""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException

from auth import current_user
from db import connect
from kindgate import kind_consistency

router = APIRouter(prefix="/api/envs", tags=["envs"])


def _kind_warnings(conn) -> list[dict]:
    """所有存在 official 规则且跨风险级 kind 混用的开关。"""
    flag_ids = [
        r["flag_id"]
        for r in conn.execute(
            "SELECT DISTINCT flag_id FROM flag_rules WHERE official=1 ORDER BY flag_id"
        ).fetchall()
    ]
    warnings: list[dict] = []
    for fid in flag_ids:
        verdict = kind_consistency(conn, fid)
        if verdict["kind_mixed"]:
            fl = conn.execute("SELECT key FROM flags WHERE id=?", (fid,)).fetchone()
            warnings.append(
                {
                    "flag_id": fid,
                    "flag_key": fl["key"] if fl else None,
                    "kinds": verdict["kinds"],
                    "releasable": False,
                    "conflicts": verdict["kind_conflicts"],
                }
            )
    return warnings


@router.get("")
def list_envs(authorization: str | None = Header(default=None)):
    current_user(authorization)
    with connect() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM environments ORDER BY risk_level, id").fetchall()]
        for env in rows:
            agg = conn.execute(
                "SELECT COUNT(*) AS c FROM flag_rules WHERE env_id=? AND official=1",
                (env["id"],),
            ).fetchone()
            env["official_rule_count"] = agg["c"]
            env["kinds_in_use"] = [
                r["kind"]
                for r in conn.execute(
                    "SELECT DISTINCT kind FROM flag_rules WHERE env_id=? AND official=1 ORDER BY kind",
                    (env["id"],),
                ).fetchall()
            ]
        kind_warnings = _kind_warnings(conn)
    return {"items": rows, "kind_warnings": kind_warnings}


@router.get("/kind-overview")
def kind_overview(authorization: str | None = Header(default=None)):
    """跨风险级环境 kind 混用总览（环境页告警面板数据源）。"""
    current_user(authorization)
    with connect() as conn:
        return {"kind_warnings": _kind_warnings(conn)}


@router.get("/{env_id}")
def get_env(env_id: int, authorization: str | None = Header(default=None)):
    current_user(authorization)
    with connect() as conn:
        row = conn.execute("SELECT * FROM environments WHERE id=?", (env_id,)).fetchone()
    if not row:
        raise HTTPException(404, detail="环境不存在")
    return dict(row)
