"""红测甲（grayroll-10）：跨风险级环境 kind 混用 -> 对比不可放行 + 拒写正式放行标记。

正确性口径（本切口择甲路径，不得与乙路径混用）：
  甲路径：kind 混用则「正式放行标记」零增（写口拒绝，compare_gate_marks 行数 delta=0）。

本文件在未修复代码上必须见红：
  - /api/compare/matrix 不给出 releasable=False 裁决（假绿）；
  - POST /api/compare/gate 不存在，或混用仍写入 releasable=1 的放行标记。

运行：
  python -m pytest tests/compare_kind_block_red.py -q
"""
from __future__ import annotations

import time
import uuid

import pytest
from fastapi.testclient import TestClient

from app import app
from db import connect, init_db

STAGING = 2
PROD = 3
DEV = 1


# --------------------------------------------------------------------------- #
# 受控矩阵夹具：每个用例独立开关，故意把跨风险级环境的 kind 写成不一致
# --------------------------------------------------------------------------- #
def _new_flag(kinds_by_env: list[tuple[int, str]], key_prefix: str = "qa.block") -> int:
    init_db()
    key = f"{key_prefix}.{uuid.uuid4().hex[:10]}"
    now = time.time()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO flags(key, title, description, owner, status, created_at) "
            "VALUES(?,?,?,?,?,?)",
            (key, key, "compare-kind-block-red", "admin", "active", now),
        )
        fid = cur.lastrowid
        for env_id, kind in kinds_by_env:
            conn.execute(
                "INSERT INTO flag_rules(flag_id, env_id, kind, percent, cohort_id, version, official, updated_at) "
                "VALUES(?,?,?,10,NULL,1,1,?)",
                (fid, env_id, kind, now),
            )
        conn.commit()
    return fid


def _table_exists(conn, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def formal_gate_marks(fid: int) -> int:
    """正式放行标记数量；旧库还没有该表时按 0 处理（保证红在行为而非夹具报错）。"""
    with connect() as conn:
        if not _table_exists(conn, "compare_gate_marks"):
            return 0
        return conn.execute(
            "SELECT COUNT(*) c FROM compare_gate_marks WHERE flag_id=?", (fid,)
        ).fetchone()["c"]


def _cleanup_flag(fid: int) -> None:
    with connect() as conn:
        for sql, args in (
            ("DELETE FROM compare_gate_marks WHERE flag_id=?", (fid,)),
            ("DELETE FROM row_locks WHERE lock_key LIKE ?", (f"%compare-kind-gate:{fid}%",)),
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
def mixed_flag():
    # 矩阵里跨环境 kind 故意不一致：staging=percent vs prod=cohort
    fid = _new_flag([(STAGING, "percent"), (PROD, "cohort")])
    yield fid
    _cleanup_flag(fid)


@pytest.fixture()
def aligned_flag():
    fid = _new_flag([(STAGING, "percent"), (PROD, "percent")])
    yield fid
    _cleanup_flag(fid)


def _admin_headers(client: TestClient) -> dict:
    token = client.post(
        "/api/login", json={"username": "admin", "password": "admin123"}
    ).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _find_matrix_row(matrix: dict, fid: int) -> dict:
    for row in matrix["matrix"]:
        if row["flag_id"] == fid:
            return row
    raise AssertionError("矩阵中未找到受控开关行")


# --------------------------------------------------------------------------- #
# 红 1：矩阵必须把跨风险级 kind 混用判为不可放行，而不是无裁决假绿
# --------------------------------------------------------------------------- #
def test_matrix_kind_mix_verdict_must_be_not_releasable(mixed_flag):
    with TestClient(app) as client:
        h = _admin_headers(client)
        r = client.get("/api/compare/matrix", headers=h)
        assert r.status_code == 200, r.text
        row = _find_matrix_row(r.json(), mixed_flag)

        kinds = {c["kind"] for c in row["cells"] if c["kind"]}
        assert {"percent", "cohort"} <= kinds  # 夹具确实造出了混用

        # 关键裁决：混用不得返回可放行
        assert row.get("kind_mixed") is True, f"矩阵未识别 kind 混用: {row}"
        assert row.get("kind_consistent") is False, f"混用却声称一致: {row}"
        assert row.get("releasable") is False, f"混用仍返回可放行（假绿）: {row}"


# --------------------------------------------------------------------------- #
# 红 2（甲路径）：混用调对比放行写口必须被拒，正式放行标记零增
# --------------------------------------------------------------------------- #
def test_jia_path_mix_write_rejected_and_formal_marks_zero_increment(mixed_flag):
    before = formal_gate_marks(mixed_flag)
    with TestClient(app) as client:
        h = _admin_headers(client)
        r = client.post(
            "/api/compare/gate",
            headers=h,
            json={"flag_id": mixed_flag, "summary": "混用也想写放行标记"},
        )
        # 拒写：必须是 4xx，绝不能是 2xx 成功
        assert 400 <= r.status_code < 500, f"混用放行写口未被拒: {r.status_code} {r.text}"
        body = r.json()
        detail = body.get("detail", body)
        blob = detail if isinstance(detail, dict) else body
        assert blob.get("releasable") is False or body.get("releasable") is False, r.text

    after = formal_gate_marks(mixed_flag)
    assert after - before == 0, f"甲路径混用却新增了正式放行标记: {before} -> {after}"


# --------------------------------------------------------------------------- #
# 修齐后可放行 + 写入的放行标记必须联查 flag_rules.kind（不得只信标记快照）
# --------------------------------------------------------------------------- #
def test_aligned_write_pass_mark_and_mark_must_join_live_rule_kind(aligned_flag):
    with TestClient(app) as client:
        h = _admin_headers(client)
        r = client.post(
            "/api/compare/gate",
            headers=h,
            json={"flag_id": aligned_flag, "summary": "两环境 kind 修齐后放行"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body.get("releasable") is True
        mark_id = body.get("mark_id") or body.get("id")
        assert mark_id

        with connect() as conn:
            mark = conn.execute(
                "SELECT * FROM compare_gate_marks WHERE id=?", (mark_id,)
            ).fetchone()
            assert mark is not None and mark["releasable"] == 1
            live_kinds = {
                row["kind"]
                for row in conn.execute(
                    "SELECT DISTINCT kind FROM flag_rules WHERE flag_id=? AND official=1",
                    (aligned_flag,),
                ).fetchall()
            }
        assert live_kinds == {"percent"}
        assert mark["kind"] == "percent"  # 标记 kind 与规则 kind 一致

        # 事后把 prod 规则改成另一种 kind（重新制造混用），旧标记不得继续充当放行依据
        with connect() as conn:
            conn.execute(
                "UPDATE flag_rules SET kind='cohort' WHERE flag_id=? AND env_id=?",
                (aligned_flag, PROD),
            )
            conn.commit()
        try:
            g = client.get(f"/api/compare/gate?flag_id={aligned_flag}", headers=h)
            assert g.status_code == 200, g.text
            gb = g.json()
            assert gb.get("releasable") is False, "规则 kind 已漂移，联查仍判可放行"
            assert gb.get("mark_valid") is False, "旧放行标记未联查规则 kind，仍被当成有效"
        finally:
            with connect() as conn:
                conn.execute(
                    "UPDATE flag_rules SET kind='percent' WHERE flag_id=? AND env_id=?",
                    (aligned_flag, PROD),
                )
                conn.commit()


# --------------------------------------------------------------------------- #
# 点名场景：notify.batch_push 的 prod/staging kind 不一致必须被拦（现场复现）
# --------------------------------------------------------------------------- #
def test_notify_batch_push_prod_staging_mix_is_blocked():
    fid = None
    with connect() as conn:
        row = conn.execute("SELECT id FROM flags WHERE key='notify.batch_push'").fetchone()
        if not row:
            pytest.skip("种子中没有 notify.batch_push")
        fid = row["id"]
        saved = {}
        for eid in (STAGING, PROD):
            old = conn.execute(
                "SELECT * FROM flag_rules WHERE flag_id=? AND env_id=? AND official=1",
                (fid, eid),
            ).fetchone()
            saved[eid] = dict(old) if old else None
        now = time.time()
        for eid, kind in ((STAGING, "percent"), (PROD, "percent_and_cohort")):
            conn.execute(
                "DELETE FROM flag_rules WHERE flag_id=? AND env_id=? AND official=1",
                (fid, eid),
            )
            conn.execute(
                "INSERT INTO flag_rules(flag_id, env_id, kind, percent, cohort_id, version, official, updated_at) "
                "VALUES(?,?,?,20,NULL,9,1,?)",
                (fid, eid, kind, now),
            )
        conn.commit()
    try:
        before = formal_gate_marks(fid)
        with TestClient(app) as client:
            h = _admin_headers(client)
            m = client.get("/api/compare/matrix", headers=h).json()
            row = _find_matrix_row(m, fid)
            assert row.get("releasable") is False, f"notify.batch_push 混用仍假绿: {row}"

            r = client.post(
                "/api/compare/gate",
                headers=h,
                json={"flag_id": fid, "summary": "prod/staging kind 不一致强写"},
            )
            assert 400 <= r.status_code < 500, r.text
        assert formal_gate_marks(fid) - before == 0
    finally:
        # 还原现场（含本用例产生的裁决审计/历史/标记痕）
        with connect() as conn:
            for eid in (STAGING, PROD):
                conn.execute(
                    "DELETE FROM flag_rules WHERE flag_id=? AND env_id=? AND official=1",
                    (fid, eid),
                )
                old = saved[eid]
                if old:
                    conn.execute(
                        "INSERT INTO flag_rules(id, flag_id, env_id, kind, percent, cohort_id, version, official, updated_at) "
                        "VALUES(:id,:flag_id,:env_id,:kind,:percent,:cohort_id,:version,:official,:updated_at)",
                        old,
                    )
            conn.execute("DELETE FROM compare_gate_marks WHERE flag_id=?", (fid,))
            conn.execute(
                "DELETE FROM change_history WHERE flag_id=? AND action LIKE 'compare_gate%'",
                (fid,),
            )
            conn.execute(
                "DELETE FROM audit_log WHERE entity LIKE 'compare_gate%' AND entity_id=?",
                (fid,),
            )
            conn.commit()
