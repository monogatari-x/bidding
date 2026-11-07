"""D5 验收测试：批量确认（要求/事实）、删除资料（软删/硬删/引用检查）、删除解析记录、审计留痕。

全部使用合成项目与合成 PDF，不触碰 S1/S2/S3 演示数据。
"""
import io
from uuid import UUID, uuid4

from reportlab.pdfgen import canvas

from app.db import SessionLocal
from app.models import (
    AuditEvent,
    Confirmation,
    Document,
    DocumentApplicability,
    DocumentVersion,
    FactRevision,
    ParseRun,
    RequirementRevision,
    SourceBlock,
)
from app.seed import TENANT_DEMO


def _make_pdf(pages: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for text in pages:
        c.setFont("Helvetica", 12)
        c.drawString(72, 720, text)
        c.showPage()
    c.save()
    return buf.getvalue()


PDF = _make_pdf([
    "D5 page one: tender notice and project code TEST-D5-001.",
    "D5 page two: bid deadline and evaluation method description.",
    "D5 page three: service scope and deliverable list.",
])


def _upload(client, pid, content=PDF, filename="d5.pdf", **overrides):
    parts = [
        ("file", (filename, content, "application/pdf")),
        ("role", (None, "tender")),
        ("classification", (None, "local_only")),
        ("scope", (None, "project_common")),
    ]
    for key, value in overrides.items():
        parts.append((key, (None, str(value))))
    return client.post(f"/api/v1/projects/{pid}/documents", files=parts)


def _new_project(client, name="D5合成项目"):
    r = client.post(
        "/api/v1/projects",
        json={"name": name, "engineering_type": "river", "service_stage": "初步设计"},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _insert_requirement(pid, quote, source_ids=None, status="candidate"):
    db = SessionLocal()
    try:
        row = RequirementRevision(
            logical_id=uuid4(),
            revision=1,
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            scope_type="project_common",
            category="other",
            quote=quote,
            mandatory=False,
            is_disqualifying=False,
            source_ids=source_ids or [],
            status=status,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return str(row.id)
    finally:
        db.close()


def _insert_fact(pid, key, value, source_ids=None, status="candidate"):
    db = SessionLocal()
    try:
        row = FactRevision(
            logical_id=uuid4(),
            revision=1,
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            scope_type="project_common",
            key=key,
            object_label=f"{key}对象",
            value_type="text",
            value=value,
            claim_type="source_fact",
            source_ids=source_ids or [],
            status=status,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return str(row.id)
    finally:
        db.close()


def _block_ids(version_id):
    db = SessionLocal()
    try:
        rows = db.query(SourceBlock).filter(SourceBlock.document_version_id == UUID(version_id)).all()
        return [str(r.id) for r in rows]
    finally:
        db.close()


def _audit_exists(action, object_id=None):
    db = SessionLocal()
    try:
        q = db.query(AuditEvent).filter(AuditEvent.action == action)
        if object_id is not None:
            q = q.filter(AuditEvent.object_id == UUID(object_id))
        return q.first() is not None
    finally:
        db.close()


def _doc_row(doc_id):
    db = SessionLocal()
    try:
        return db.query(Document).filter(Document.id == UUID(doc_id)).first()
    finally:
        db.close()


# ---------------- 批量确认 ----------------

def test_batch_confirm_requirements(as_alice):
    pid = _new_project(as_alice, "D5批量确认-要求")
    a = _insert_requirement(pid, "候选要求A")
    b = _insert_requirement(pid, "候选要求B")
    rejected = _insert_requirement(pid, "已驳回要求", status="rejected")
    unknown = str(uuid4())

    r = as_alice.post(
        "/api/v1/requirements/batch-confirm",
        json={"ids": [a, b, rejected, unknown]},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["confirmed"] == 2
    assert body["skipped"] == 2
    assert set(body["skipped_ids"]) == {rejected, unknown}
    assert set(body["confirmed_ids"]) == {a, b}

    db = SessionLocal()
    try:
        rows = {
            str(x.id): x
            for x in db.query(RequirementRevision).filter(
                RequirementRevision.id.in_([UUID(a), UUID(b), UUID(rejected)])
            )
        }
        assert rows[a].status == "confirmed" and rows[a].confirmation_id is not None
        assert rows[b].status == "confirmed"
        assert rows[rejected].status == "rejected"  # 非候选不处理
        reasons = [
            c.reason
            for c in db.query(Confirmation).filter(
                Confirmation.object_revision_id.in_([UUID(a), UUID(b)])
            )
        ]
        assert reasons == ["批量确认", "批量确认"]
    finally:
        db.close()
    assert _audit_exists("requirement.batch_confirm")


def test_batch_confirm_facts(as_alice):
    pid = _new_project(as_alice, "D5批量确认-事实")
    f1 = _insert_fact(pid, "bid_bond_amount", "50000")
    f2 = _insert_fact(pid, "service_duration", "30")
    confirmed = _insert_fact(pid, "tender_no", "X-1", status="confirmed")

    r = as_alice.post("/api/v1/facts/batch-confirm", json={"ids": [f1, f2, confirmed]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["confirmed"] == 2 and body["skipped"] == 1

    db = SessionLocal()
    try:
        for fid in (f1, f2):
            row = db.query(FactRevision).filter(FactRevision.id == UUID(fid)).first()
            assert row.status == "confirmed" and row.confirmation_id is not None
    finally:
        db.close()
    assert _audit_exists("fact.batch_confirm")


def test_batch_confirm_cross_project_owner_ok_and_unknown_skipped(as_alice):
    p1 = _new_project(as_alice, "D5批量-跨项目1")
    p2 = _new_project(as_alice, "D5批量-跨项目2")
    a = _insert_requirement(p1, "项目1要求")
    b = _insert_requirement(p2, "项目2要求")
    r = as_alice.post("/api/v1/requirements/batch-confirm", json={"ids": [a, b, str(uuid4())]})
    assert r.status_code == 200, r.text
    assert r.json()["confirmed"] == 2
    assert r.json()["skipped"] == 1


def test_batch_confirm_outsider_forbidden(as_alice, as_bob):
    pid = _new_project(as_alice, "D5批量-非成员")
    rid = _insert_requirement(pid, "非成员不可确认")
    r = as_bob.post("/api/v1/requirements/batch-confirm", json={"ids": [rid]})
    assert r.status_code == 403, r.text
    db = SessionLocal()
    try:
        row = db.query(RequirementRevision).filter(RequirementRevision.id == UUID(rid)).first()
        assert row.status == "candidate"  # 未产生半批数据
    finally:
        db.close()


# ---------------- 删除资料 ----------------

def test_soft_delete_document(as_alice):
    pid = _new_project(as_alice, "D5软删")
    doc = _upload(as_alice, pid).json()
    assert doc["lifecycle_status"] == "active"

    r = as_alice.delete(f"/api/v1/documents/{doc['id']}")
    assert r.status_code == 200, r.text
    assert r.json()["mode"] == "soft"

    listed = as_alice.get(f"/api/v1/projects/{pid}/documents").json()
    assert doc["id"] not in {d["id"] for d in listed}
    assert _doc_row(doc["id"]).lifecycle_status == "deleted"
    assert _audit_exists("document.soft_delete", doc["id"])

    # 幂等：重复软删不报错
    again = as_alice.delete(f"/api/v1/documents/{doc['id']}")
    assert again.status_code == 200 and again.json().get("already") is True


def test_hard_delete_document_without_references(as_alice):
    pid = _new_project(as_alice, "D5硬删无引用")
    doc = _upload(as_alice, pid).json()
    vid = doc["latest_version"]["id"]
    assert as_alice.post(f"/api/v1/document-versions/{vid}/parse").status_code == 200
    assert _block_ids(vid)

    r = as_alice.delete(f"/api/v1/documents/{doc['id']}?hard=true")
    assert r.status_code == 200, r.text
    assert r.json()["mode"] == "hard"

    db = SessionLocal()
    try:
        assert db.query(Document).filter(Document.id == UUID(doc["id"])).first() is None
        assert db.query(DocumentVersion).filter(DocumentVersion.document_id == UUID(doc["id"])).count() == 0
        assert db.query(DocumentApplicability).filter(
            DocumentApplicability.document_version_id == UUID(vid)
        ).count() == 0
        assert db.query(ParseRun).filter(ParseRun.document_version_id == UUID(vid)).count() == 0
        assert db.query(SourceBlock).filter(SourceBlock.document_version_id == UUID(vid)).count() == 0
    finally:
        db.close()
    assert _audit_exists("document.hard_delete", doc["id"])


def test_hard_delete_document_with_multiple_versions(as_alice):
    """多版本（版本链自引用 predecessor_id）硬删必须成功，不能因外键顺序失败。"""
    pid = _new_project(as_alice, "D5硬删多版本")
    doc = _upload(as_alice, pid).json()
    # 同一文档追加第二版（predecessor_id 指向 v1，形成自引用外键）
    doc2 = _upload(
        as_alice,
        pid,
        content=_make_pdf(["D5 revised version two content."]),
        filename="d5-rev2.pdf",
        document_id=doc["id"],
    ).json()
    assert doc2["latest_version"]["revision"] == 2
    assert as_alice.post(f"/api/v1/document-versions/{doc2['latest_version']['id']}/parse").status_code == 200

    r = as_alice.delete(f"/api/v1/documents/{doc['id']}?hard=true")
    assert r.status_code == 200, r.text
    db = SessionLocal()
    try:
        assert db.query(DocumentVersion).filter(DocumentVersion.document_id == UUID(doc["id"])).count() == 0
    finally:
        db.close()


def test_hard_delete_document_referenced_returns_409(as_alice):
    pid = _new_project(as_alice, "D5硬删被引用")
    doc = _upload(as_alice, pid).json()
    vid = doc["latest_version"]["id"]
    as_alice.post(f"/api/v1/document-versions/{vid}/parse")
    blocks = _block_ids(vid)
    _insert_requirement(pid, "引用了原文块的要求", source_ids=[blocks[0]])
    _insert_fact(pid, "bid_bond_amount", "10000", source_ids=[blocks[1]])

    r = as_alice.delete(f"/api/v1/documents/{doc['id']}?hard=true")
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["code"] == "DOCUMENT_REFERENCED"
    assert body["details"]["requirements"] == 1
    assert body["details"]["facts"] == 1
    assert set(body["details"]["referencing_types"]) == {"requirement", "fact"}
    # 文档未被删除
    assert _doc_row(doc["id"]) is not None
    assert _block_ids(vid)


def test_outsider_cannot_delete_document(as_alice, as_bob):
    pid = _new_project(as_alice, "D5删除-非成员")
    doc = _upload(as_alice, pid).json()
    r = as_bob.delete(f"/api/v1/documents/{doc['id']}")
    assert r.status_code == 403, r.text
    assert _doc_row(doc["id"]).lifecycle_status == "active"


# ---------------- 删除解析记录 ----------------

def test_delete_parse_run_ok_and_audit(as_alice):
    pid = _new_project(as_alice, "D5解析记录删除")
    doc = _upload(as_alice, pid).json()
    vid = doc["latest_version"]["id"]
    run = as_alice.post(f"/api/v1/document-versions/{vid}/parse").json()
    assert _block_ids(vid)

    r = as_alice.delete(f"/api/v1/parse-runs/{run['id']}")
    assert r.status_code == 200, r.text
    assert r.json()["blocks"] > 0

    db = SessionLocal()
    try:
        assert db.query(ParseRun).filter(ParseRun.id == UUID(run["id"])).first() is None
        assert db.query(SourceBlock).filter(SourceBlock.parse_run_id == UUID(run["id"])).count() == 0
    finally:
        db.close()
    assert _audit_exists("parse_run.delete", run["id"])

    # 删除后可以重新解析（不因旧记录存在而复用）
    again = as_alice.post(f"/api/v1/document-versions/{vid}/parse")
    assert again.status_code == 200 and again.json()["id"] != run["id"]


def test_delete_parse_run_referenced_returns_409(as_alice):
    pid = _new_project(as_alice, "D5解析记录被引用")
    doc = _upload(as_alice, pid).json()
    vid = doc["latest_version"]["id"]
    run = as_alice.post(f"/api/v1/document-versions/{vid}/parse").json()
    blocks = _block_ids(vid)
    _insert_requirement(pid, "引用解析记录的原文块", source_ids=[blocks[0]])

    r = as_alice.delete(f"/api/v1/parse-runs/{run['id']}")
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "PARSE_RUN_REFERENCED"
    assert r.json()["details"]["requirements"] == 1
    db = SessionLocal()
    try:
        assert db.query(ParseRun).filter(ParseRun.id == UUID(run["id"])).first() is not None
        assert db.query(SourceBlock).filter(SourceBlock.parse_run_id == UUID(run["id"])).count() > 0
    finally:
        db.close()


def test_outsider_cannot_delete_parse_run(as_alice, as_bob):
    pid = _new_project(as_alice, "D5解析删除-非成员")
    doc = _upload(as_alice, pid).json()
    run = as_alice.post(f"/api/v1/document-versions/{doc['latest_version']['id']}/parse").json()
    assert as_bob.delete(f"/api/v1/parse-runs/{run['id']}").status_code == 403
