"""在线求值：给定主体键，返回开关在某环境是否命中。"""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from auth import current_user
from db import connect
from kindgate import gate_verdict, kind_consistency
from policies import combine_rule, eval_percent
from validators import require_str

router = APIRouter(prefix="/api/evaluate", tags=["evaluate"])


class EvalIn(BaseModel):
    flag_key: str
    env_code: str
    subject_key: str


class CrossEnvIn(BaseModel):
    flag_key: str
    subject_key: str


def _eval_rule_for_subject(conn, rule, flag_key: str, subject: str) -> dict:
    """按某环境正式规则求值，返回命中明细。"""
    percent_hit = eval_percent(subject, int(rule["percent"]), flag_key)
    cohort_hit = False
    if rule["cohort_id"]:
        cohort_hit = bool(
            conn.execute(
                "SELECT 1 FROM cohort_members WHERE cohort_id=? AND subject_key=?",
                (rule["cohort_id"], subject),
            ).fetchone()
        )
    enabled = combine_rule(rule["kind"], percent_hit, cohort_hit)
    return {
        "enabled": enabled,
        "kind": rule["kind"],
        "percent": rule["percent"],
        "percent_hit": percent_hit,
        "cohort_hit": cohort_hit,
        "version": rule["version"],
    }


@router.post("")
def evaluate(body: EvalIn, authorization: str | None = Header(default=None)):
    current_user(authorization)
    flag_key = require_str(body.flag_key, "开关键", 2)
    env_code = require_str(body.env_code, "环境", 2)
    subject = require_str(body.subject_key, "主体键", 1)
    with connect() as conn:
        fl = conn.execute("SELECT * FROM flags WHERE key=?", (flag_key,)).fetchone()
        if not fl:
            raise HTTPException(404, detail="开关不存在")
        env = conn.execute("SELECT * FROM environments WHERE code=?", (env_code,)).fetchone()
        if not env:
            raise HTTPException(404, detail="环境不存在")
        # grayroll-10：任何求值分支都携带跨风险级 kind 裁决，避免“无信号=假一致”
        gate = gate_verdict(conn, fl["id"], env["id"])
        cross_fields = {
            "kind_mixed": gate["kind_mixed"],
            "mixed": gate["kind_mixed"],
            "kind_consistent": gate["kind_consistent"],
            "consistent": gate["kind_consistent"],
            "cross_env_consistent": gate["cross_env_consistent"],
            "releasable": gate["releasable"],
            "can_release": gate["releasable"],
            "adjudicated": gate["adjudicated"],
            "mark_valid": gate["mark_valid"],
            "cross_env_kinds": gate["envs"],
            "kind_conflicts": gate["kind_conflicts"],
            "kind_gate": gate,
        }
        if fl["status"] == "killed":
            return {
                "enabled": False,
                "reason": "flag_killed",
                "flag_key": flag_key,
                "env_code": env_code,
                "subject_key": subject,
                **cross_fields,
            }
        if fl["status"] == "archived":
            return {
                "enabled": False,
                "reason": "flag_archived",
                "flag_key": flag_key,
                "env_code": env_code,
                "subject_key": subject,
                **cross_fields,
            }
        ov = conn.execute(
            "SELECT * FROM overrides WHERE flag_id=? AND env_id=? AND subject_key=? AND active=1",
            (fl["id"], env["id"], subject),
        ).fetchone()
        if ov:
            enabled = ov["effect"] == "force_on"
            return {
                "enabled": enabled,
                "reason": f"override:{ov['effect']}",
                "flag_key": flag_key,
                "env_code": env_code,
                "subject_key": subject,
                "version": None,
                **cross_fields,
            }
        rule = conn.execute(
            "SELECT * FROM flag_rules WHERE flag_id=? AND env_id=? AND official=1",
            (fl["id"], env["id"]),
        ).fetchone()
        if not rule:
            return {
                "enabled": False,
                "reason": "no_official_rule",
                "flag_key": flag_key,
                "env_code": env_code,
                "subject_key": subject,
                **cross_fields,
            }
        detail = _eval_rule_for_subject(conn, rule, flag_key, subject)
        return {
            "reason": "rule",
            "flag_key": flag_key,
            "env_code": env_code,
            "subject_key": subject,
            **detail,
            **cross_fields,
        }


@router.post("/cross-env")
def evaluate_cross_env(body: CrossEnvIn, authorization: str | None = Header(default=None)):
    """同一主体跨所有有正式规则的风险级环境求值，显式暴露 kind/行为分裂。"""
    current_user(authorization)
    flag_key = require_str(body.flag_key, "开关键", 2)
    subject = require_str(body.subject_key, "主体键", 1)
    with connect() as conn:
        fl = conn.execute("SELECT * FROM flags WHERE key=?", (flag_key,)).fetchone()
        if not fl:
            raise HTTPException(404, detail="开关不存在")
        gate = gate_verdict(conn, fl["id"])
        env_results = []
        for item in gate["envs"]:
            rule = conn.execute(
                "SELECT * FROM flag_rules WHERE id=?", (item["rule_id"],)
            ).fetchone()
            evaluated = _eval_rule_for_subject(conn, rule, flag_key, subject)
            env_results.append(
                {
                    "env_id": item["env_id"],
                    "env_code": item["env_code"],
                    "risk_level": item["risk_level"],
                    **evaluated,
                }
            )
        if fl["status"] == "killed":
            for e in env_results:
                e["enabled"] = False
                e["reason"] = "flag_killed"
        elif fl["status"] == "archived":
            for e in env_results:
                e["enabled"] = False
                e["reason"] = "flag_archived"
        else:
            for e in env_results:
                e.setdefault("reason", "rule")
    return {
        "flag_key": flag_key,
        "subject_key": subject,
        "envs": env_results,
        "split_enabled": len({e["enabled"] for e in env_results}) > 1,
        **{k: gate[k] for k in (
            "kinds", "kind", "kind_mixed", "mixed", "kind_consistent",
            "consistent", "cross_env_consistent", "releasable", "can_release",
            "blocked", "reason", "kind_conflicts", "conflicts", "adjudicated",
            "mark_valid",
        )},
    }


@router.get("/board")
def eval_board(authorization: str | None = Header(default=None)):
    """总览：各环境正式规则摘要，并附跨风险级 kind 混用告警。"""
    current_user(authorization)
    with connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT r.flag_id, f.key AS flag_key, f.status, e.code AS env_code,
                       e.risk_level, r.kind, r.percent, r.version, r.cohort_id
                FROM flag_rules r
                JOIN flags f ON f.id=r.flag_id
                JOIN environments e ON e.id=r.env_id
                WHERE r.official=1
                ORDER BY f.key, e.risk_level
                """
            ).fetchall()
        ]
        by_status = [
            dict(x)
            for x in conn.execute("SELECT status, COUNT(*) c FROM flags GROUP BY status").fetchall()
        ]
        flag_ids = sorted({r["flag_id"] for r in rows})
        kind_reports = []
        for fid in flag_ids:
            verdict = kind_consistency(conn, fid)
            if verdict["kind_mixed"]:
                fl = conn.execute("SELECT key FROM flags WHERE id=?", (fid,)).fetchone()
                kind_reports.append(
                    {
                        "flag_id": fid,
                        "flag_key": fl["key"] if fl else None,
                        "kinds": verdict["kinds"],
                        "releasable": False,
                        "conflicts": verdict["kind_conflicts"],
                    }
                )
    return {"rules": rows, "by_status": by_status, "kind_warnings": kind_reports}
