"""跨风险级环境 kind 一致性与「对比放行标记」领域口径（grayroll-10）。

正确性口径 —— 本切口写路径择「甲路径」，当日封死，不与乙路径混用：

* 只统计 ``flag_rules.official=1`` 的正式规则，按环境风险级 risk_level 排序；
* 同一 flag 在不同风险级环境上出现 >=2 种 distinct kind，即「kind 混用」；
* 混用 => 对比/求值一律 ``releasable=False``（不可放行）；
* 甲路径写口：混用直接拒绝，正式放行标记表 compare_gate_marks **零增**
  （不写任何影子放行草案 —— 那是乙路径，本切口不提供、不混用）；
* 放行标记不能自证有效：读取时必须联查 flag_rules 的实时 kind，
  实时 kind 已漂移/混用，则旧标记 ``mark_valid=False``、不得放行。

本模块只放无 FastAPI 路由的纯领域逻辑，供对比/求值/规则/环境/发布五个服务共用，
避免任何一个服务自说自话造成求值行为分裂。
"""
from __future__ import annotations

GATE_LOCK_PREFIX = "compare-kind-gate"

# 裁决原因码
REASON_MIXED = "kind_mixed"
REASON_ALIGNED = "kind_aligned"
REASON_NO_RULE = "no_official_rule"


class GateRejected(Exception):
    """对比放行写口被拒绝（kind 混用 400 / 锁争用 409）。

    app.py 注册统一 handler，把它渲染成顶层就带 ok/releasable/code 的 JSON，
    同时保留字符串 detail 以兼容既有 api.js 与常规客户端。
    """

    def __init__(self, status_code: int, code: str, message: str, verdict: dict | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.verdict = verdict or {}


def gate_lock_key(flag_id: int, env_id: int | None = None) -> str:
    """对比放行写口互斥键。跨环境裁决天然按 flag；指定 env 时细化到 flag:env。"""
    key = f"{GATE_LOCK_PREFIX}:{int(flag_id)}"
    if env_id:
        key += f":{int(env_id)}"
    return key


def official_env_kinds(conn, flag_id: int) -> list[dict]:
    """联查 environments(risk_level) + flag_rules(official=1) 的各环境 kind。"""
    rows = conn.execute(
        """
        SELECT r.id AS rule_id, r.env_id, e.code AS env_code, e.risk_level,
               r.kind, r.percent, r.version, r.cohort_id
        FROM flag_rules r
        JOIN environments e ON e.id = r.env_id
        WHERE r.flag_id = ? AND r.official = 1
        ORDER BY e.risk_level, e.id
        """,
        (flag_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def kind_consistency(conn, flag_id: int) -> dict:
    """返回某 flag 跨风险级环境的 kind 一致性裁决（全部字段为实时规则真相）。"""
    envs = official_env_kinds(conn, flag_id)
    kinds: list[str] = []
    for item in envs:
        if item["kind"] and item["kind"] not in kinds:
            kinds.append(item["kind"])

    mixed = len(kinds) >= 2
    has_rule = bool(envs)

    conflicts: list[dict] = []
    for i in range(len(envs)):
        for j in range(i + 1, len(envs)):
            a, b = envs[i], envs[j]
            if a["kind"] != b["kind"]:
                conflicts.append(
                    {
                        "env_a": a["env_code"],
                        "env_b": b["env_code"],
                        "kind_a": a["kind"],
                        "kind_b": b["kind"],
                        "risk_a": a["risk_level"],
                        "risk_b": b["risk_level"],
                        "cross_risk": a["risk_level"] != b["risk_level"],
                    }
                )

    if not has_rule:
        reason, releasable = REASON_NO_RULE, False
    elif mixed:
        reason, releasable = REASON_MIXED, False
    else:
        reason, releasable = REASON_ALIGNED, True

    consistent = has_rule and not mixed
    return {
        "flag_id": flag_id,
        "envs": envs,
        "kinds": kinds,
        "kind": kinds[0] if len(kinds) == 1 else None,
        "kind_count": len(kinds),
        # 多组同义字段，方便各页面/调用方按自己的词汇取值
        "mixed": mixed,
        "kind_mixed": mixed,
        "consistent": consistent,
        "kind_consistent": consistent,
        "cross_env_consistent": consistent,
        "releasable": releasable,
        "can_release": releasable,
        "passable": releasable,
        "blocked": not releasable,
        "reason": reason,
        "kind_conflicts": conflicts,
        "conflicts": conflicts,
    }


def _gate_table_exists(conn) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='compare_gate_marks'"
    ).fetchone() is not None


def latest_mark(conn, flag_id: int, env_id: int | None = None) -> dict | None:
    if not _gate_table_exists(conn):
        return None
    if env_id is None:
        row = conn.execute(
            "SELECT * FROM compare_gate_marks WHERE flag_id=? AND env_id IS NULL "
            "ORDER BY id DESC LIMIT 1",
            (flag_id,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM compare_gate_marks WHERE flag_id=? AND env_id=? "
            "ORDER BY id DESC LIMIT 1",
            (flag_id, env_id),
        ).fetchone()
    return dict(row) if row else None


def mark_joined_valid(conn, mark: dict | None, verdict: dict) -> bool:
    """放行标记必须联查规则 kind：快照 kind 要等于实时唯一 kind，且实时不得混用。"""
    if not mark or not verdict.get("kind_consistent"):
        return False
    if mark.get("kind") != verdict.get("kind"):
        return False
    # 显式 SQL 联查复核：该 kind 必须仍存在，且正式规则 distinct kind 数恰为 1
    fid = mark["flag_id"]
    live = conn.execute(
        "SELECT COUNT(DISTINCT kind) AS c FROM flag_rules WHERE flag_id=? AND official=1",
        (fid,),
    ).fetchone()["c"]
    same_kind = conn.execute(
        "SELECT COUNT(*) AS c FROM flag_rules "
        "WHERE flag_id=? AND official=1 AND kind=?",
        (fid, mark["kind"]),
    ).fetchone()["c"]
    return live == 1 and same_kind >= 1


def gate_verdict(conn, flag_id: int, env_id: int | None = None) -> dict:
    """一致性裁决 + 最新正式放行标记的联查有效性。"""
    verdict = kind_consistency(conn, flag_id)
    mark = latest_mark(conn, flag_id, env_id)
    mark_valid = mark_joined_valid(conn, mark, verdict)
    verdict.update(
        {
            "mark": mark,
            "latest_mark": mark,
            "mark_valid": mark_valid,
            # 已裁决 = 持有一枚经实时规则 kind 联查有效的正式放行标记
            "adjudicated": mark_valid,
        }
    )
    # 关键不变量：任何旧标记都不能把实时 kind 混用「救」成可放行
    if not verdict["kind_consistent"]:
        verdict["releasable"] = False
        verdict["can_release"] = False
        verdict["passable"] = False
        verdict["blocked"] = True
    return verdict
