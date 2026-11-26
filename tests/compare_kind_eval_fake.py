"""红测乙（grayroll-10）：求值服务不得把「未裁决的跨环境 kind 混用」当成双环境一致。

现状假绿：/api/evaluate 只在单环境内按本环境 kind 求值，staging 与 prod 的 kind
分裂时两次请求都返回 200 reason=rule，没有任何跨环境一致性裁决，等于把混用放成一致。

修复后口径：
  - 单环境求值响应必须带 kind_mixed / kind_consistent / releasable；
  - 新增 /api/evaluate/cross-env 对同一主体跨风险级环境求值，显式给出分裂裁决。

运行：
  python -m pytest tests/compare_kind_eval_fake.py -q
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


def _new_mixed_flag() -> tuple[int, str]:
    init_db()
    key = f"qa.evalfake.{uuid.uuid4().hex[:10]}"
    now = time.time()
    with connect() as conn:
        fid = conn.execute(
            "INSERT INTO flags(key, title, description, owner, status, created_at) "
            "VALUES(?,?,?,?,?,?)",
            (key, key, "compare-kind-eval-fake", "admin", "active", now),
        ).lastrowid
        # staging 走百分比，prod 走人群：同一主体在两环境的命中语义分裂
        conn.execute(
            "INSERT INTO flag_rules(flag_id, env_id, kind, percent, cohort_id, version, official, updated_at) "
            "VALUES(?,?, 'percent', 100, NULL, 1, 1, ?)",
            (fid, STAGING, now),
        )
        conn.execute(
            "INSERT INTO flag_rules(flag_id, env_id, kind, percent, cohort_id, version, official, updated_at) "
            "VALUES(?,?, 'cohort', 0, NULL, 1, 1, ?)",
            (fid, PROD, now),
        )
        conn.commit()
    return fid, key


def _cleanup(fid: int) -> None:
    with connect() as conn:
        for sql, args in (
            ("DELETE FROM compare_gate_marks WHERE flag_id=?", (fid,)),
            ("DELETE FROM change_history WHERE flag_id=?", (fid,)),
            ("DELETE FROM flag_rules WHERE flag_id=?", (fid,)),
            ("DELETE FROM flags WHERE id=?", (fid,)),
        ):
            try:
                conn.execute(sql, args)
            except Exception:
                pass
        conn.commit()


@pytest.fixture()
def mixed():
    fid, key = _new_mixed_flag()
    yield fid, key
    _cleanup(fid)


def _h(client: TestClient) -> dict:
    token = client.post(
        "/api/login", json={"username": "admin", "password": "admin123"}
    ).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_single_env_eval_must_report_unadjudicated_mix(mixed):
    _, key = mixed
    with TestClient(app) as client:
        h = _h(client)
        summaries = []
        for code in ("staging", "prod"):
            r = client.post(
                "/api/evaluate",
                headers=h,
                json={"flag_key": key, "env_code": code, "subject_key": "u-kind-split"},
            )
            assert r.status_code == 200, r.text
            b = r.json()
            # 单环境求值本身仍成功，但必须带出跨环境 kind 裁决
            assert b.get("kind_mixed") is True, f"{code} 求值未报 kind 混用: {b}"
            assert b.get("kind_consistent") is False, f"{code} 把混用当成一致: {b}"
            assert b.get("cross_env_consistent") is False, f"{code} cross_env 一致性假绿: {b}"
            assert b.get("releasable") is False
            # 未裁决混用不得被标记 adjudicated
            assert b.get("adjudicated") is False, f"未裁决混用却称已裁决: {b}"
            summaries.append((code, b.get("kind"), b.get("enabled")))

        # 100% percent 规则必命中；无 cohort 的 cohort 规则必不命中 —— 行为确实分裂
        by_code = {c: (kind, enabled) for c, kind, enabled in summaries}
        assert by_code["staging"][0] == "percent"
        assert by_code["prod"][0] == "cohort"


def test_cross_env_eval_endpoint_must_expose_split(mixed):
    _, key = mixed
    with TestClient(app) as client:
        h = _h(client)
        r = client.post(
            "/api/evaluate/cross-env",
            headers=h,
            json={"flag_key": key, "subject_key": "u-kind-split"},
        )
        assert r.status_code == 200, r.text
        b = r.json()
        assert b.get("kind_mixed") is True, b
        assert b.get("kind_consistent") is False, f"跨环境求值把混用判成一致: {b}"
        assert b.get("releasable") is False, b
        kinds = {e["kind"] for e in b["envs"]}
        assert {"percent", "cohort"} <= kinds
        codes = {e["env_code"] for e in b["envs"]}
        assert {"staging", "prod"} <= codes


def test_aligned_kinds_eval_reports_consistent():
    init_db()
    key = f"qa.evalalign.{uuid.uuid4().hex[:10]}"
    now = time.time()
    fid = None
    with connect() as conn:
        fid = conn.execute(
            "INSERT INTO flags(key, title, description, owner, status, created_at) "
            "VALUES(?,?,?,?,?,?)",
            (key, key, "align", "admin", "active", now),
        ).lastrowid
        for eid in (STAGING, PROD):
            conn.execute(
                "INSERT INTO flag_rules(flag_id, env_id, kind, percent, cohort_id, version, official, updated_at) "
                "VALUES(?,?, 'percent', 10, NULL, 1, 1, ?)",
                (fid, eid, now),
            )
        conn.commit()
    try:
        with TestClient(app) as client:
            h = _h(client)
            r = client.post(
                "/api/evaluate",
                headers=h,
                json={"flag_key": key, "env_code": "prod", "subject_key": "u-x"},
            )
            assert r.status_code == 200, r.text
            b = r.json()
            assert b.get("kind_mixed") is False
            assert b.get("kind_consistent") is True, b
    finally:
        _cleanup(fid)
