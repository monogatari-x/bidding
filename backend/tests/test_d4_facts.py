"""D4 验收测试：事实表、事实 API、标段隔离（AC-04）、DOCX 事实来源回链。

AC-04：项目公共事实/要求对 A、B 标段都可见；A 标段专有事实/要求不能出现在 B 标段查询中。
"""
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.db import SessionLocal
from app.models import Confirmation, FactRevision, RequirementRevision
from app.seed import TENANT_DEMO


@pytest.fixture()
def project_lots(as_alice):
    r = as_alice.post(
        "/api/v1/projects",
        json={"name": "D4标段隔离项目", "engineering_type": "reservoir", "service_stage": "初步设计"},
    )
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    lot_a = as_alice.post(f"/api/v1/projects/{pid}/lots", json={"code": "LOT-A", "name": "A标段"}).json()
    lot_b = as_alice.post(f"/api/v1/projects/{pid}/lots", json={"code": "LOT-B", "name": "B标段"}).json()
    return pid, lot_a["id"], lot_b["id"]


def _insert_fact(pid, key, value, unit=None, scope_type="project_common", lot_id=None):
    db = SessionLocal()
    try:
        fact = FactRevision(
            logical_id=uuid4(),
            revision=1,
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            scope_type=scope_type,
            lot_id=UUID(lot_id) if lot_id else None,
            key=key,
            object_label=f"{key}对象",
            value_type="duration" if unit else "text",
            value=value,
            unit=unit,
            conditions={"start_event": None, "stage": None, "condition": None,
                        "frequency": None, "vertical_datum": None, "station": None},
            claim_type="source_fact",
            source_ids=[],
            status="candidate",
        )
        db.add(fact)
        db.commit()
        db.refresh(fact)
        return str(fact.id)
    finally:
        db.close()


def _insert_requirement(pid, quote, scope_type="project_common", lot_id=None):
    db = SessionLocal()
    try:
        req = RequirementRevision(
            logical_id=uuid4(),
            revision=1,
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            scope_type=scope_type,
            lot_id=UUID(lot_id) if lot_id else None,
            category="other",
            quote=quote,
            mandatory=False,
            is_disqualifying=False,
            source_ids=[],
            status="candidate",
        )
        db.add(req)
        db.commit()
        db.refresh(req)
        return str(req.id)
    finally:
        db.close()


def test_facts_lot_isolation_ac04(as_alice, project_lots):
    pid, lot_a, lot_b = project_lots
    common_id = _insert_fact(pid, "service_duration", "90", "日历天")
    a_id = _insert_fact(pid, "service_duration", "120", "日历天", "lot_specific", lot_a)
    b_id = _insert_fact(pid, "service_duration", "150", "日历天", "lot_specific", lot_b)

    all_rows = as_alice.get(f"/api/v1/projects/{pid}/facts").json()
    assert {r["id"] for r in all_rows} == {common_id, a_id, b_id}

    a_rows = as_alice.get(f"/api/v1/projects/{pid}/facts?lot_id={lot_a}").json()
    assert {r["id"] for r in a_rows} == {common_id, a_id}
    assert b_id not in {r["id"] for r in a_rows}

    b_rows = as_alice.get(f"/api/v1/projects/{pid}/facts?lot_id={lot_b}").json()
    assert {r["id"] for r in b_rows} == {common_id, b_id}
    assert a_id not in {r["id"] for r in b_rows}

    # 按范围筛选
    common_rows = as_alice.get(f"/api/v1/projects/{pid}/facts?scope_type=project_common").json()
    assert {r["id"] for r in common_rows} == {common_id}


def test_requirements_lot_isolation_ac04(as_alice, project_lots):
    pid, lot_a, lot_b = project_lots
    common_id = _insert_requirement(pid, "项目公共要求")
    a_id = _insert_requirement(pid, "A标段专有要求", "lot_specific", lot_a)
    b_id = _insert_requirement(pid, "B标段专有要求", "lot_specific", lot_b)

    a_rows = as_alice.get(f"/api/v1/projects/{pid}/requirements?lot_id={lot_a}").json()
    assert {r["id"] for r in a_rows} == {common_id, a_id}
    assert b_id not in {r["id"] for r in a_rows}
    b_rows = as_alice.get(f"/api/v1/projects/{pid}/requirements?lot_id={lot_b}").json()
    assert {r["id"] for r in b_rows} == {common_id, b_id}


def test_fact_list_excludes_rejected_by_default(as_alice, project_lots):
    pid, _, _ = project_lots
    keep = _insert_fact(pid, "tender_no", "TEST-001")
    drop = _insert_fact(pid, "tender_no", "TEST-002")
    assert as_alice.post(
        f"/api/v1/facts/{drop}/confirm", json={"decision": "reject", "reason": "与原文不符"}
    ).status_code == 200
    rows = as_alice.get(f"/api/v1/projects/{pid}/facts").json()
    assert {r["id"] for r in rows} == {keep}
    rejected = as_alice.get(f"/api/v1/projects/{pid}/facts?status=rejected").json()
    assert {r["id"] for r in rejected} == {drop}


def test_fact_confirm_and_reject_audit(as_alice, project_lots):
    pid, _, _ = project_lots
    fid = _insert_fact(pid, "bid_bond_amount", "50000", "元")
    r = as_alice.post(f"/api/v1/facts/{fid}/confirm", json={"decision": "confirm"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "confirmed"
    assert r.json()["confirmation_id"]

    fid2 = _insert_fact(pid, "bid_validity", "90", "日历天")
    missing = as_alice.post(f"/api/v1/facts/{fid2}/confirm", json={"decision": "reject"})
    assert missing.status_code == 422 and missing.json()["code"] == "REASON_REQUIRED"
    ok = as_alice.post(
        f"/api/v1/facts/{fid2}/confirm", json={"decision": "reject", "reason": "原文为60天"}
    )
    assert ok.status_code == 200 and ok.json()["status"] == "rejected"

    db = SessionLocal()
    try:
        decisions = {
            c.object_revision_id: c.decision
            for c in db.query(Confirmation).filter(Confirmation.object_revision_id.in_([UUID(fid), UUID(fid2)]))
        }
    finally:
        db.close()
    assert decisions[UUID(fid)] == "confirm"
    assert decisions[UUID(fid2)] == "reject"


def test_fact_scope_constraints_db(project_lots):
    pid, lot_a, _ = project_lots
    db = SessionLocal()
    try:
        db.add(
            FactRevision(
                logical_id=uuid4(), revision=1, tenant_id=TENANT_DEMO, project_id=UUID(pid),
                scope_type="project_common", lot_id=UUID(lot_a),  # 非法：公共事实带标段
                key="x", object_label="x", value_type="text", value="x",
            )
        )
        db.commit()
        pytest.fail("project_common 带 lot_id 应被数据库拒绝")
    except IntegrityError:
        db.rollback()
    finally:
        db.close()

    db = SessionLocal()
    try:
        db.add(
            FactRevision(
                logical_id=uuid4(), revision=1, tenant_id=TENANT_DEMO, project_id=UUID(pid),
                scope_type="lot_specific", lot_id=None,  # 非法：标段专有缺 lot_id
                key="x", object_label="x", value_type="text", value="x",
            )
        )
        db.commit()
        pytest.fail("lot_specific 缺 lot_id 应被数据库拒绝")
    except IntegrityError:
        db.rollback()
    finally:
        db.close()


def test_fact_outsider_forbidden(as_bob, project_lots):
    pid, _, _ = project_lots
    _insert_fact(pid, "quality_standard", "合格")
    assert as_bob.get(f"/api/v1/projects/{pid}/facts").status_code == 403
