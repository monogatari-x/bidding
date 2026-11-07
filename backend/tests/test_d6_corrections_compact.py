"""D6 测试：P02 分页查看/页文本更正（含引用复核标记）+ P03 精简视图（可解释合并）。

全部使用合成项目与合成 PDF；不触碰 S1/S2/S3 真实资料。
"""
import hashlib
import io
from uuid import UUID, uuid4

from reportlab.pdfgen import canvas

from app.db import SessionLocal
from app.models import (
    AuditEvent,
    FactRevision,
    Membership,
    RequirementRevision,
    SourceBlock,
    SourceBlockCorrection,
    User,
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
    "D6 page one: tender notice, project code TEST-D6-001.",
    "D6 page two: bid bond amount is 10000 CNY.",
    "D6 page three: service period is 30 calendar days.",
])


def _upload(client, pid, content=PDF, filename="d6.pdf"):
    parts = [
        ("file", (filename, content, "application/pdf")),
        ("role", (None, "tender")),
        ("classification", (None, "local_only")),
        ("scope", (None, "project_common")),
    ]
    return client.post(f"/api/v1/projects/{pid}/documents", files=parts)


def _new_project(client, name="D6合成项目"):
    r = client.post(
        "/api/v1/projects",
        json={"name": name, "engineering_type": "river", "service_stage": "初步设计"},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _parse(client, doc):
    vid = doc["latest_version"]["id"]
    r = client.post(f"/api/v1/document-versions/{vid}/parse")
    assert r.status_code == 200, r.text
    return vid


def _blocks_of(version_id):
    db = SessionLocal()
    try:
        return (
            db.query(SourceBlock)
            .filter(SourceBlock.document_version_id == UUID(version_id))
            .order_by(SourceBlock.page_no)
            .all()
        )
    finally:
        db.close()


def _insert_requirement(
    pid, quote, *, category="other", score=None, status="candidate", source_ids=None,
    mandatory=False,
):
    db = SessionLocal()
    try:
        row = RequirementRevision(
            logical_id=uuid4(),
            revision=1,
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            scope_type="project_common",
            category=category,
            quote=quote,
            score=score,
            mandatory=mandatory,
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


def _insert_fact(pid, key, value, unit=None, status="candidate", source_ids=None):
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
            unit=unit,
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


def _get_row(model, row_id):
    db = SessionLocal()
    try:
        return db.query(model).filter(model.id == UUID(row_id)).first()
    finally:
        db.close()


# ---------------- 任务 A：分页查看 / 页文本更正 ----------------

def test_pages_list_and_correction_flow(as_alice):
    pid = _new_project(as_alice, "D6-更正流程")
    doc = _upload(as_alice, pid).json()
    vid = _parse(as_alice, doc)
    blocks = _blocks_of(vid)
    assert len(blocks) == 3
    b1, b2 = blocks[0], blocks[1]
    old_text, old_sha = b1.text, b1.content_sha256

    pages = as_alice.get(f"/api/v1/document-versions/{vid}/pages")
    assert pages.status_code == 200, pages.text
    page_list = pages.json()
    assert [p["page_no"] for p in page_list] == [1, 2, 3]
    assert page_list[0]["block_id"] == str(b1.id)
    assert "TEST-D6-001" in page_list[0]["text"]
    assert page_list[0]["corrected"] is False and page_list[0]["corrections_count"] == 0

    req_id = _insert_requirement(
        pid, "引用第一页的已确认要求", status="confirmed", source_ids=[str(b1.id)]
    )
    fact_id = _insert_fact(pid, "bid_bond_amount", "10000", source_ids=[str(b2.id)])

    # 保存更正
    r = as_alice.put(
        f"/api/v1/source-blocks/{b1.id}",
        json={"text": "更正后的第一页：项目编号 TEST-D6-001（人工校正 OCR 错字）", "reason": "OCR 错字"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["changed"] is True
    assert body["requirements_marked"] == 1 and body["facts_marked"] == 0
    assert body["block"]["extraction_quality"] == "corrected"
    assert body["block"]["text"].startswith("更正后的第一页")

    db = SessionLocal()
    try:
        block = db.query(SourceBlock).filter(SourceBlock.id == b1.id).first()
        assert block.text == body["block"]["text"]
        assert block.content_sha256 == hashlib.sha256(block.text.encode("utf-8")).hexdigest()
        assert block.content_sha256 != old_sha
        corr = db.query(SourceBlockCorrection).filter(SourceBlockCorrection.block_id == b1.id).all()
        assert len(corr) == 1
        assert corr[0].old_text == old_text and corr[0].new_text == block.text
        assert corr[0].actor_id is not None and corr[0].reason == "OCR 错字"
        req = db.query(RequirementRevision).filter(RequirementRevision.id == UUID(req_id)).first()
        fact = db.query(FactRevision).filter(FactRevision.id == UUID(fact_id)).first()
        assert req.needs_recheck is True  # 已确认要求：必须标记
        assert fact.needs_recheck is False  # 引用的是另一页，不应被误标
        audit = (
            db.query(AuditEvent)
            .filter(AuditEvent.action == "source_block.correct", AuditEvent.object_id == b1.id)
            .first()
        )
        assert audit is not None
        assert audit.detail["page_no"] == 1 and audit.detail["requirements_marked"] == 1
    finally:
        db.close()

    # 分页接口回显更正状态与原文
    page1 = as_alice.get(f"/api/v1/document-versions/{vid}/pages").json()[0]
    assert page1["corrected"] is True and page1["corrections_count"] == 1
    assert page1["original_text"] == old_text
    assert page1["extraction_quality"] == "corrected"

    # P03 列表带出“需复核”
    reqs = as_alice.get(f"/api/v1/projects/{pid}/requirements").json()
    assert next(x for x in reqs if x["id"] == req_id)["needs_recheck"] is True

    # 历史可查（时间正序、有操作人）
    hist = as_alice.get(f"/api/v1/source-blocks/{b1.id}/corrections")
    assert hist.status_code == 200
    assert len(hist.json()) == 1 and hist.json()[0]["actor_name"] == "项目负责人甲"

    # 恢复原文：写第二条历史，文本与质量回到原样
    r = as_alice.put(f"/api/v1/source-blocks/{b1.id}", json={"restore": True})
    assert r.status_code == 200, r.text
    assert r.json()["block"]["text"] == old_text
    assert r.json()["block"]["extraction_quality"] == "textlayer"
    assert len(as_alice.get(f"/api/v1/source-blocks/{b1.id}/corrections").json()) == 2

    # 清空本页：text 为空、块仍在、sha 为空串哈希
    r = as_alice.put(f"/api/v1/source-blocks/{b1.id}", json={"text": "", "reason": "本页空白"})
    assert r.status_code == 200, r.text
    block = _get_row(SourceBlock, str(b1.id))
    assert block is not None and block.text == ""
    assert block.content_sha256 == hashlib.sha256(b"").hexdigest()
    assert len(as_alice.get(f"/api/v1/source-blocks/{b1.id}/corrections").json()) == 3

    # 人工确认后解除“需复核”
    r = as_alice.post(
        f"/api/v1/requirements/{req_id}/confirm", json={"decision": "confirm"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["needs_recheck"] is False


def test_correction_permissions(as_alice, as_bob, as_carol):
    pid = _new_project(as_alice, "D6-更正权限")
    doc = _upload(as_alice, pid).json()
    vid = _parse(as_alice, doc)
    b1 = _blocks_of(vid)[0]

    # 非成员：分页/更正/历史全部 403
    assert as_bob.get(f"/api/v1/document-versions/{vid}/pages").status_code == 403
    assert as_bob.put(f"/api/v1/source-blocks/{b1.id}", json={"text": "x" * 20}).status_code == 403
    assert as_bob.get(f"/api/v1/source-blocks/{b1.id}/corrections").status_code == 403

    # reviewer 可看不可改
    db = SessionLocal()
    try:
        bob = db.query(User).filter(User.account == "bob", User.tenant_id == TENANT_DEMO).first()
        db.add(Membership(tenant_id=TENANT_DEMO, user_id=bob.id, project_id=UUID(pid), role="reviewer"))
        db.commit()
    finally:
        db.close()
    assert as_bob.get(f"/api/v1/document-versions/{vid}/pages").status_code == 200
    r = as_bob.put(f"/api/v1/source-blocks/{b1.id}", json={"text": "reviewer 不应该能改"})
    assert r.status_code == 403, r.text

    # 跨租户：块不可见（404），不泄露
    r = as_carol.put(f"/api/v1/source-blocks/{b1.id}", json={"text": "cross tenant"})
    assert r.status_code == 404, r.text

    # 无更正历史时恢复原文 → 409，不产生副作用
    r = as_alice.put(f"/api/v1/source-blocks/{b1.id}", json={"restore": True})
    assert r.status_code == 409 and r.json()["code"] == "NOTHING_TO_RESTORE"


# ---------------- 任务 B：精简视图 ----------------

def test_compact_requirements_explainable_grouping(as_alice):
    pid = _new_project(as_alice, "D6-精简要求")
    base = "本次招标投标人须具有独立法人资格（独立企业法人或事业单位法人）"
    dup = "本次招标投标人须具有独立法人资格（独立企业法人或事业单位法人）。"
    parent = _insert_requirement(pid, "资信业绩部分：50.00分", category="scoring", score="50.00")
    child = _insert_requirement(
        pid, "资信业绩部分：专业负责人具有水利专业中级职称得 2 分", category="scoring", score="2"
    )
    _insert_requirement(pid, "勘察设计方案部分：30.00分", category="scoring", score="30.00")
    a = _insert_requirement(pid, base, category="eligibility", mandatory=True)
    b = _insert_requirement(pid, dup, category="eligibility")
    bond_low = _insert_requirement(pid, "投标保证金为 50000 元", category="other")
    bond_high = _insert_requirement(pid, "投标保证金为 80000 元", category="other")
    _insert_requirement(pid, "☑不允许", category="format")
    _insert_requirement(pid, "—90—", category="format")
    _insert_requirement(pid, "第 12 页 共 100 页", category="format")
    # 文字高度相似、只差条款号：必须视为不同要求，不能合并
    clause_a = _insert_requirement(
        pid, "注：投标人应根据投标人须知第 3.5.1 项的要求在本表后附相关证明材料。",
        category="eligibility",
    )
    clause_b = _insert_requirement(
        pid, "注：投标人应根据投标人须知第 3.5.2 项的要求在本表后附相关证明材料。",
        category="eligibility",
    )

    full = as_alice.get(f"/api/v1/projects/{pid}/requirements?view=full").json()
    assert isinstance(full, list) and len(full) == 12

    r = as_alice.get(f"/api/v1/projects/{pid}/requirements?view=compact")
    assert r.status_code == 200, r.text
    data = r.json()
    s = data["summary"]
    assert s["raw"] == 12
    assert s["ignored"] == 3
    assert s["merged"] == 2
    assert s["canonical"] == len(data["groups"]) == 7

    def group_with_quote(fragment):
        return next(g for g in data["groups"] if fragment in g["main"]["quote"])

    elig = group_with_quote("独立法人资格")
    assert elig["count"] == 2 and len(elig["merged_ids"]) == 1
    assert {elig["main"]["id"], *elig["merged_ids"]} == {a, b}

    scoring_parent = next(g for g in data["groups"] if g["main"]["id"] == parent)
    assert scoring_parent["child_ids"] == [child]
    assert scoring_parent["count"] == 2

    # 不同金额绝不能合并
    bond_group = next(g for g in data["groups"] if g["main"]["id"] == bond_low)
    assert bond_high not in bond_group["merged_ids"] and bond_high not in bond_group["child_ids"]
    assert any(g["main"]["id"] == bond_high for g in data["groups"])

    # 只差条款号的两条必须各自成组（不能被相似度合并）
    group_ids = [[g["main"]["id"], *g["merged_ids"], *g["child_ids"]] for g in data["groups"]]
    assert not any(clause_a in g and clause_b in g for g in group_ids)
    assert any(g["main"]["id"] == clause_a for g in data["groups"])
    assert any(g["main"]["id"] == clause_b for g in data["groups"])

    # 精简视图不改变状态、不自动确认
    statuses = {it["id"]: it["status"] for it in data["items"]}
    assert all(v == "candidate" for v in statuses.values())


def test_compact_facts_group_by_key_with_conflict(as_alice):
    pid = _new_project(as_alice, "D6-精简事实")
    f1 = _insert_fact(pid, "bid_bond_amount", "50000", unit="元")
    f2 = _insert_fact(pid, "bid_bond_amount", "50000", unit="元")
    f3 = _insert_fact(pid, "bid_bond_amount", "80000", unit="元")
    _insert_fact(pid, "service_duration", "30", unit="日历天")

    full = as_alice.get(f"/api/v1/projects/{pid}/facts?view=full").json()
    assert len(full) == 4

    data = as_alice.get(f"/api/v1/projects/{pid}/facts?view=compact").json()
    assert data["summary"] == {"raw": 4, "groups": 2, "conflicts": 1}
    bond = next(g for g in data["groups"] if g["key"] == "bid_bond_amount")
    assert bond["count"] == 3 and bond["has_conflict"] is True
    assert {bond["main"]["id"], *bond["ids"]} >= {f1, f2, f3}
    duration = next(g for g in data["groups"] if g["key"] == "service_duration")
    assert duration["has_conflict"] is False and duration["count"] == 1


def test_batch_confirm_clears_needs_recheck(as_alice):
    pid = _new_project(as_alice, "D6-批量解除复核")
    rid = _insert_requirement(pid, "批量确认后解除需复核")
    db = SessionLocal()
    try:
        row = db.query(RequirementRevision).filter(RequirementRevision.id == UUID(rid)).first()
        row.needs_recheck = True
        db.commit()
    finally:
        db.close()

    r = as_alice.post("/api/v1/requirements/batch-confirm", json={"ids": [rid]})
    assert r.status_code == 200, r.text
    assert r.json()["confirmed"] == 1
    assert _get_row(RequirementRevision, rid).needs_recheck is False
