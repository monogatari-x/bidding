"""D9 验收测试：真实目录规划 + 覆盖矩阵 + 全链路“按意见重新生成”。

LLM 全部 stub（monkeypatch），不访问真实网关；SQLite / PostgreSQL(bid_poc_test) 双库可跑。
"""
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.db import SessionLocal
from app.llm import LLMError, LLMResult
from app.models import (
    AuditEvent,
    Chapter,
    ChapterPlanHistory,
    ChapterRevision,
    FactRevision,
    Membership,
    RequirementRevision,
)
from app.seed import TENANT_DEMO, USER_BOB
from app.services import chapter_generation as cg
from app.services import chapter_revision_ops as ops
from app.services import outline_plan as op
from app.services import reextract as rx
from app.services import rerecognize as rr
from app.services import scoring_classify

from tests.test_d8_chapters import StubLLM, _add_member, _block, _chapter, _fact, _req


# ---------------------------------------------------------------------------
# fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture()
def install_stub(monkeypatch):
    def _install(*outputs):
        stub = StubLLM(outputs)
        for module in (cg, ops, rx):
            monkeypatch.setattr(module, "AnthropicCompatClient", lambda *a, **k: stub)
        return stub

    return _install


@pytest.fixture()
def project(as_alice):
    r = as_alice.post(
        "/api/v1/projects",
        json={"name": "D9测试项目", "engineering_type": "river", "service_stage": "初步设计"},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _plan(chapters: list[dict]) -> dict:
    return {"chapters": chapters}


def _ch(title, req_ids=None, *, key=None, level=1, parent_key=None, covers=None, target=1800):
    return {
        "key": key or f"c_{uuid4().hex[:6]}",
        "title": title,
        "objective": f"{title}的目标说明。",
        "level": level,
        "parent_key": parent_key,
        "target_length": target,
        "requirement_revision_ids": req_ids or [],
        "covers_scoring_ids": covers or [],
    }


def _simple_plan(n=8, req_ids=None) -> dict:
    return _plan(
        [_ch(f"标准章节{i + 1}", req_ids or [], key=f"c{i + 1}", target=1800) for i in range(n)]
    )


def _revision(
    pid,
    chapter_id,
    blocks,
    *,
    claims=None,
    snapshot=None,
    revision=1,
    issues=None,
    questions=None,
    responses=None,
    needs_recheck=False,
):
    db = SessionLocal()
    try:
        row = ChapterRevision(
            tenant_id=TENANT_DEMO,
            chapter_id=UUID(chapter_id),
            revision=revision,
            content_json={
                "blocks": blocks,
                "claims": claims or [],
                "requirement_responses": responses or [],
            },
            input_snapshot=snapshot or {},
            model="stub",
            prompt_version="d9-test",
            status="draft",
            source_state="has_sources",
            issues=issues or [],
            open_questions=questions or [],
            needs_recheck=needs_recheck,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return str(row.id)
    finally:
        db.close()


def _audits(action):
    db = SessionLocal()
    try:
        rows = (
            db.query(AuditEvent)
            .filter(AuditEvent.action == action)
            .order_by(AuditEvent.created_at)
            .all()
        )
        return [{"id": str(r.id), "object_id": str(r.object_id), "detail": r.detail or {}} for r in rows]
    finally:
        db.close()


def _db_row(model, row_id):
    db = SessionLocal()
    try:
        return db.query(model).filter(model.id == UUID(str(row_id))).first()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# A. 目录：真实规划 / 数量校验 / 覆盖矩阵 / 归档 / 手工维护
# ---------------------------------------------------------------------------


def test_classify_scoring_four_categories():
    technical = [
        "技术方案完整、思路清晰得 10 分",
        "勘察设计方案合理可行得 30 分",
        "质量保证措施与进度计划完善得 5 分",
        "岗位职责明确、人员配备齐全得 2-1.4 分",
    ]
    commercial = [
        "资信业绩部分：50.00 分",
        "类似项目业绩：2022 年以来河道工程勘察设计业绩得 10 分",
        "设计负责人具有水利水电工程专业高级职称得 4 分",
        "投标人具有工程勘察专业类乙级及以上资质得 2 分",
    ]
    price = [
        "投标报价：20.00 分",
        "投标报价等于评标基准价得满分，每多下浮 1% 扣 0.5 分",
        "采用有效报价的平均数确定评标基准价",
    ]
    rules = [
        "评分分值计算保留小数点后两位，第三位四舍五入",
        "本次评标采用综合评估法，按评分标准打分并推荐中标候选人",
        "综合评分相等时，以投标报价得分高的优先",
        "按本章第 2.2.4（1）目规定的评审因素和分值对资信业绩部分计算出得分 A",
    ]
    for expected, quotes in (
        (scoring_classify.TECHNICAL, technical),
        (scoring_classify.COMMERCIAL, commercial),
        (scoring_classify.PRICE, price),
        (scoring_classify.RULES, rules),
    ):
        assert len(quotes) >= 2
        for quote in quotes:
            req = SimpleNamespace(quote=quote, interpretation=None)
            assert scoring_classify.classify_scoring(req) == expected, (expected, quote)
    # 拿不准的默认技术
    ambiguous = SimpleNamespace(quote="工作机制能有效运作得 2-1.4 分", interpretation=None)
    assert scoring_classify.classify_scoring(ambiguous) == scoring_classify.TECHNICAL
    # interpretation 里的“评分标准”不能覆盖 quote 的商务属性（S1 真实数据踩坑）
    business = SimpleNamespace(
        quote="类似项目业绩：2022 年以来河道工程勘察设计业绩得 10 分",
        interpretation="业绩评分标准",
    )
    assert scoring_classify.classify_scoring(business) == scoring_classify.COMMERCIAL
    # dict 入参同样支持
    assert (
        scoring_classify.classify_scoring({"quote": "投标报价：20 分", "interpretation": ""})
        == scoring_classify.PRICE
    )


def test_coverage_only_counts_technical(as_alice, project):
    t1 = _req(project, "技术方案完整、思路清晰得 10 分", category="scoring", score="10")
    t2 = _req(project, "勘察设计方案合理可行得 8 分", category="scoring", score="8")
    c1 = _req(project, "资信业绩部分：50.00 分", category="scoring", score="50.00")
    p1 = _req(project, "投标报价：20.00 分", category="scoring", score="20.00")
    r1 = _req(project, "评分分值计算保留小数点后两位，第三位四舍五入", category="scoring")
    _chapter(project, [t1])

    cov = as_alice.get(f"/api/v1/projects/{project}/chapters/coverage").json()
    assert cov["technical_total"] == 2
    assert cov["covered"] == 1
    assert [u["requirement_revision_id"] for u in cov["uncovered"]] == [t2]
    assert all(u["classification"] == "technical" for u in cov["uncovered"])
    assert cov["commercial_count"] == 1 and len(cov["commercial"]) == 1
    assert cov["price_count"] == 1 and len(cov["price"]) == 1
    assert cov["rules_count"] == 1 and len(cov["rules"]) == 1
    assert cov["commercial"][0]["requirement_revision_id"] == c1
    assert cov["price"][0]["requirement_revision_id"] == p1
    assert cov["rules"][0]["requirement_revision_id"] == r1
    assert cov["scoring_total"] == 5


def test_outline_real_generation_coverage_and_prompt(as_alice, project, install_stub):
    block = _block(project, "评分项一 10 分 评分项二 5 分 评分项三 8 分 评分项四 3 分")
    s1 = _req(project, "评分项一：总体方案 10 分", category="scoring", score="10", source_ids=[block])
    s2 = _req(project, "评分项二：勘察方案 5 分", category="scoring", score="5")
    s3 = _req(project, "评分项三：进度保证 8 分", category="scoring", score="8")
    s4 = _req(project, "评分项四：后续服务 3 分", category="scoring", score="3")
    fmt = _req(
        project,
        "投标文件目录应按第六章“投标文件格式”编排，章节顺序不得调整。",
        category="format",
        mandatory=True,
    )
    service = _req(project, "完成初步设计阶段勘察设计工作", category="service")

    plan = _plan(
        [
            _ch("项目理解与建设条件", [s1, s2], key="c1", covers=[s1, s2]),
            _ch("勘察工作方案", [s3], key="c2", covers=[s3]),
            _ch("设计技术路线与方案比选", [service], key="c3"),
            _ch("工程重点难点及对策", [service], key="c4"),
            _ch("河道治理专业设计方案", [service], key="c5"),
            _ch("质量保证体系与成果审查", [service], key="c6"),
            _ch("进度计划与人员组织", [service], key="c7"),
            _ch("成果交付与档案管理", [service], key="c8"),
            _ch("项目理解补充说明", [service], key="c1_1", level=2, parent_key="c1"),
        ]
    )
    stub = install_stub(plan)
    resp = as_alice.post(f"/api/v1/projects/{project}/outline:generate", json={})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert len(data["chapters"]) == 9
    assert sum(1 for c in data["chapters"] if c["level"] == 1) == 8
    child = next(c for c in data["chapters"] if c["level"] == 2)
    parent = next(c for c in data["chapters"] if c["title"] == "项目理解与建设条件")
    assert child["parent_id"] == parent["id"]
    assert data["coverage"]["scoring_total"] == 4
    assert data["coverage"]["technical_total"] == 4
    assert data["coverage"]["covered"] == 3
    assert data["coverage"]["commercial_count"] == 0
    assert data["coverage"]["price_count"] == 0
    assert data["coverage"]["rules_count"] == 0
    uncovered = data["coverage"]["uncovered"]
    assert len(uncovered) == 1
    assert uncovered[0]["requirement_revision_id"] == s4
    assert "评分项四" in uncovered[0]["quote"]
    assert uncovered[0]["score"] == "3"
    assert any("未被任何章节覆盖" in w for w in data["warnings"])
    assert data["usage"]["model"] == "stub-model"

    prompt = stub.calls[0]["messages"][0]["content"]
    assert "标准章节库" in prompt
    assert "勘察工作方案" in prompt
    assert "第六章“投标文件格式”" in prompt
    assert "评分项一：总体方案 10 分" in prompt
    assert "评分项四：后续服务 3 分" in prompt
    assert stub.calls[0]["thinking"] is False

    listed = as_alice.get(f"/api/v1/projects/{project}/chapters").json()
    assert len(listed) == 9
    with_cov = as_alice.get(
        f"/api/v1/projects/{project}/chapters?with_coverage=1"
    ).json()
    assert len(with_cov["chapters"]) == 9
    assert with_cov["coverage"]["covered"] == 3
    cov = as_alice.get(f"/api/v1/projects/{project}/chapters/coverage").json()
    assert cov["scoring_total"] == 4 and len(cov["uncovered"]) == 1

    audits = _audits("outline.generate")
    assert audits and audits[-1]["detail"]["scoring_total"] == 4
    assert audits[-1]["detail"]["scoring_uncovered"] == 1
    assert audits[-1]["detail"]["mode"] == "standard"


def test_outline_count_out_of_range_retries_then_502(as_alice, project, install_stub):
    _req(project, "要求")
    stub = install_stub(_simple_plan(5), _simple_plan(5), _simple_plan(5))
    resp = as_alice.post(f"/api/v1/projects/{project}/outline:generate", json={})
    assert resp.status_code == 502, resp.text
    assert resp.json()["code"] == "LLM_OUTPUT_INVALID"
    assert "6~20" in resp.json()["message"]
    assert len(stub.calls) == 3
    assert as_alice.get(f"/api/v1/projects/{project}/chapters").json() == []


def test_outline_count_retry_then_success(as_alice, project, install_stub):
    req = _req(project, "要求")
    stub = install_stub(_simple_plan(5, [req]), _simple_plan(8, [req]))
    resp = as_alice.post(f"/api/v1/projects/{project}/outline:generate", json={})
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["chapters"]) == 8
    assert len(stub.calls) == 2
    assert "上一次输出不合格" in stub.calls[1]["messages"][0]["content"]


def test_outline_confirmed_refused(as_alice, project, install_stub):
    req = _req(project, "要求")
    _chapter(project, [req], status="confirmed")
    stub = install_stub()
    resp = as_alice.post(f"/api/v1/projects/{project}/outline:generate", json={})
    assert resp.status_code == 409
    assert resp.json()["code"] == "OUTLINE_CONFIRMED"
    assert len(stub.calls) == 0


def test_outline_requirement_whitelist_filtered(as_alice, project, install_stub):
    req = _req(project, "真实要求")
    fake = str(uuid4())
    chapters = [_ch(f"章节{i + 1}", [req], key=f"c{i + 1}") for i in range(7)]
    chapters.append(_ch("含伪造ID章节", [fake, req], key="c8"))
    install_stub(_plan(chapters))
    resp = as_alice.post(f"/api/v1/projects/{project}/outline:generate", json={})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    last = data["chapters"][-1]
    assert last["requirement_revision_ids"] == [req]
    assert any("白名单" in w for w in data["warnings"])
    assert fake not in json.dumps(data["chapters"], ensure_ascii=False)


def test_outline_demo_three_chapters(as_alice, project, install_stub):
    req = _req(project, "要求")
    demo = {
        "chapters": [
            {"title": "项目理解与技术路线", "objective": "理解", "level": 1, "target_length": 1800,
             "requirement_revision_ids": [req]},
            {"title": "重点难点及对策", "objective": "难点", "level": 1, "target_length": 1600,
             "requirement_revision_ids": [req]},
            {"title": "质量、进度与成果交付", "objective": "交付", "level": 1, "target_length": 1600,
             "requirement_revision_ids": [req]},
        ]
    }
    stub = install_stub(demo)
    resp = as_alice.post(
        f"/api/v1/projects/{project}/outline:generate", json={"demo": True}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert len(data["chapters"]) == 3
    assert data["coverage"]["scoring_total"] == 0
    assert "正好 3 章" in stub.calls[0]["system"]
    assert _audits("outline.generate")[-1]["detail"]["mode"] == "demo"


def test_outline_generation_archives_old_drafts_and_keeps_revisions(
    as_alice, project, install_stub
):
    req = _req(project, "要求")
    old_id = _chapter(project, [req], title="旧目录第一章")
    rev_id = _revision(
        project,
        old_id,
        [{"id": "b1", "type": "paragraph", "text": "旧正文内容"}],
    )
    install_stub(_simple_plan(6, [req]))
    resp = as_alice.post(f"/api/v1/projects/{project}/outline:generate", json={})
    assert resp.status_code == 200, resp.text
    listed = as_alice.get(f"/api/v1/projects/{project}/chapters").json()
    assert len(listed) == 6
    assert all(c["id"] != old_id for c in listed)

    db = SessionLocal()
    try:
        old = db.query(Chapter).filter(Chapter.id == UUID(old_id)).first()
        assert old is not None and old.archived is True and old.order_no < 0
    finally:
        db.close()
    old_rev = as_alice.get(f"/api/v1/chapter-revisions/{rev_id}")
    assert old_rev.status_code == 200
    assert old_rev.json()["blocks"][0]["text"] == "旧正文内容"
    assert _audits("outline.generate")[-1]["detail"]["archived_previous"] == 1


def test_manual_chapter_add_reorder_delete(as_alice, as_bob, project):
    r1 = _req(project, "要求一")
    r2 = _req(project, "要求二")
    ids = []
    for i in range(3):
        r = as_alice.post(
            f"/api/v1/projects/{project}/chapters",
            json={"title": f"手工章节{i + 1}", "objective": "目标", "requirement_revision_ids": [r1]},
        )
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    listed = as_alice.get(f"/api/v1/projects/{project}/chapters").json()
    assert [c["order_no"] for c in listed] == [1, 2, 3]

    moved = as_alice.patch(f"/api/v1/chapters/{ids[2]}", json={"order_no": 1})
    assert moved.status_code == 200, moved.text
    listed = as_alice.get(f"/api/v1/projects/{project}/chapters").json()
    assert [c["title"] for c in listed] == ["手工章节3", "手工章节1", "手工章节2"]
    assert [c["order_no"] for c in listed] == [1, 2, 3]

    deleted = as_alice.delete(f"/api/v1/chapters/{ids[1]}")
    assert deleted.status_code == 200, deleted.text
    listed = as_alice.get(f"/api/v1/projects/{project}/chapters").json()
    assert [c["order_no"] for c in listed] == [1, 2]

    has_rev = _chapter(project, [r2], title="有正文的章节")
    _revision(project, has_rev, [{"id": "b1", "type": "paragraph", "text": "正文"}])
    blocked = as_alice.delete(f"/api/v1/chapters/{has_rev}")
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "CHAPTER_HAS_REVISIONS"

    other = as_alice.post(
        "/api/v1/projects",
        json={"name": "别的项目", "engineering_type": "river", "service_stage": "初步设计"},
    ).json()
    foreign = _req(other["id"], "别项目要求")
    bad = as_alice.post(
        f"/api/v1/projects/{project}/chapters",
        json={"title": "越界关联", "requirement_revision_ids": [foreign]},
    )
    assert bad.status_code == 422 and bad.json()["code"] == "REQUIREMENT_NOT_IN_PROJECT"
    empty = as_alice.post(f"/api/v1/projects/{project}/chapters", json={"title": "  "})
    assert empty.status_code == 422 and empty.json()["code"] == "TITLE_REQUIRED"

    _add_member(project, role="reviewer", user_id=USER_BOB)
    assert as_bob.post(
        f"/api/v1/projects/{project}/chapters", json={"title": "越权"}
    ).status_code == 403
    assert as_bob.delete(f"/api/v1/chapters/{ids[0]}").status_code == 403


# ---------------------------------------------------------------------------
# B1. 要求重新识别
# ---------------------------------------------------------------------------


def test_requirement_reextract_success(as_alice, project, install_stub):
    block = _block(project, "投标人须具备水利行业乙级及以上资质，本项目不接受联合体投标。")
    req = _req(
        project,
        "投标人须具备水利行业乙级及以上资质，本项目不接受联合体投标。",
        category="eligibility",
        source_ids=[block],
        mandatory=True,
    )
    stub = install_stub(
        {
            "category": "rejection",
            "quote": "本项目不接受联合体投标。",
            "mandatory": True,
            "is_disqualifying": True,
            "score": None,
            "interpretation": "该条属于否决项，投标人不得组成联合体。",
        }
    )
    resp = as_alice.post(
        f"/api/v1/requirements/{req}/reextract",
        json={"instruction": "这条应归为否决项，并标记为强制"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    new_rev = data["revision"]
    assert new_rev["id"] != req
    assert new_rev["logical_id"] == str(_db_row(RequirementRevision, req).logical_id)
    assert new_rev["revision"] == 2
    assert new_rev["status"] == "candidate"
    assert new_rev["category"] == "rejection"
    assert new_rev["is_disqualifying"] is True
    assert new_rev["quote"] == "本项目不接受联合体投标。"
    assert new_rev["needs_recheck"] is False
    assert data["previous_revision"] == 1
    assert data["previous_quote"].startswith("投标人须具备")
    assert data["usage"]["input_tokens"] == 111

    old = _db_row(RequirementRevision, req)
    assert old.status == "superseded"
    assert stub.calls and "这条应归为否决项" in stub.calls[0]["messages"][0]["content"]

    audits = _audits("requirement.reextract")
    assert audits
    assert audits[-1]["detail"]["instruction"] == "这条应归为否决项，并标记为强制"
    assert audits[-1]["detail"]["new_revision"] == 2

    live = as_alice.get(f"/api/v1/projects/{project}/requirements").json()
    live_ids = [x["id"] for x in live]
    assert new_rev["id"] in live_ids and req not in live_ids


def test_requirement_reextract_quote_not_grounded_422(as_alice, project, install_stub):
    block = _block(project, "投标人须具备水利行业乙级及以上资质。")
    req = _req(project, "投标人须具备水利行业乙级及以上资质", source_ids=[block])
    stub = install_stub(
        {
            "category": "eligibility",
            "quote": "这句话在原文里根本不存在。",
            "mandatory": False,
            "is_disqualifying": False,
            "score": None,
            "interpretation": "x",
        },
        {
            "category": "eligibility",
            "quote": "还是不存在的一句话。",
            "mandatory": False,
            "is_disqualifying": False,
            "score": None,
            "interpretation": "x",
        },
    )
    resp = as_alice.post(
        f"/api/v1/requirements/{req}/reextract", json={"instruction": "改一下"}
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "QUOTE_NOT_GROUNDED"
    assert len(stub.calls) == 2
    assert "无法在原文页中逐字找到" in stub.calls[1]["messages"][0]["content"]
    assert _db_row(RequirementRevision, req).status == "candidate"
    db = SessionLocal()
    try:
        assert db.query(RequirementRevision).filter(RequirementRevision.logical_id == UUID(
            str(_db_row(RequirementRevision, req).logical_id)
        )).count() == 1
    finally:
        db.close()


# ---------------------------------------------------------------------------
# B2. 事实重新识别
# ---------------------------------------------------------------------------


def test_fact_reextract_value_grounding(as_alice, project, install_stub):
    block = _block(project, "投标保证金为人民币 50 万元，投标有效期 90 日历天。")
    fact = _fact(
        project,
        "bid_bond_amount",
        "20",
        unit="万元",
        status="confirmed",
        source_ids=[block],
    )
    stub = install_stub(
        {
            "key": "bid_bond_amount",
            "object_label": "投标保证金",
            "value_type": "decimal",
            "value": "50",
            "unit": "万元",
            "conditions": None,
            "quote": "投标保证金为人民币 50 万元，投标有效期 90 日历天。",
            "claim_type": "source_fact",
        }
    )
    resp = as_alice.post(
        f"/api/v1/facts/{fact}/reextract",
        json={"instruction": "保证金应为 50 万元，请按原文更正"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    new = data["revision"]
    assert new["revision"] == 2
    assert new["status"] == "candidate"
    assert new["value"] == "50"
    assert new["unit"] == "万元"
    assert "投标保证金为人民币 50 万元" in (new["quote"] or "")
    assert data["previous_value"] == "20"
    assert _db_row(FactRevision, fact).status == "superseded"
    audits = _audits("fact.reextract")
    assert audits and audits[-1]["detail"]["instruction"].startswith("保证金应为")
    assert "50" in stub.calls[0]["messages"][0]["content"]

    # 新一轮：模型给出原文不存在的 88 → 422 且不落库
    stub2 = install_stub(
        {
            "key": "bid_bond_amount",
            "object_label": "投标保证金",
            "value_type": "decimal",
            "value": "88",
            "unit": "万元",
            "conditions": None,
            "quote": "投标保证金为人民币 50 万元，投标有效期 90 日历天。",
            "claim_type": "source_fact",
        },
        {
            "key": "bid_bond_amount",
            "object_label": "投标保证金",
            "value_type": "decimal",
            "value": "88",
            "unit": "万元",
            "conditions": None,
            "quote": "投标保证金为人民币 50 万元，投标有效期 90 日历天。",
            "claim_type": "source_fact",
        },
    )
    bad = as_alice.post(
        f"/api/v1/facts/{new['id']}/reextract", json={"instruction": "改成 88"}
    )
    assert bad.status_code == 422, bad.text
    assert bad.json()["code"] == "VALUE_NOT_GROUNDED"
    assert len(stub2.calls) == 2
    db = SessionLocal()
    try:
        logical = UUID(str(_db_row(FactRevision, new["id"]).logical_id))
        rows = (
            db.query(FactRevision)
            .filter(FactRevision.logical_id == logical)
            .order_by(FactRevision.revision)
            .all()
        )
        assert [r.revision for r in rows] == [1, 2]
        assert rows[-1].status == "candidate" and rows[-1].value == "50"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# B3. 按意见重做本章目录
# ---------------------------------------------------------------------------


def test_chapter_replan_history_and_body_needs_recheck(as_alice, project, install_stub):
    block = _block(project, "重点难点包括深基坑与汛期施工。")
    r1 = _req(project, "重点难点分析", source_ids=[block])
    r2 = _req(project, "质量保证措施", category="scoring", score="10")
    chapter = _chapter(project, [r1], title="旧章节标题")
    rev_id = _revision(
        project,
        chapter,
        [{"id": "b1", "type": "paragraph", "text": "旧正文"}],
        snapshot={"requirement_revision_ids": [r1], "fact_revision_ids": [], "source_block_ids": [block]},
    )
    fake = str(uuid4())
    install_stub(
        {
            "title": "工程重点难点及对策（拆分为独立一章）",
            "objective": "单独识别重点难点并给出对策。",
            "target_length": 2600,
            "requirement_revision_ids": [r1, r2, fake],
            "covers_scoring_ids": [r2],
        }
    )
    resp = as_alice.post(
        f"/api/v1/chapters/{chapter}/replan",
        json={"instruction": "把重点难点单独拆成一章，并关联质量评分项"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["chapter"]["title"] == "工程重点难点及对策（拆分为独立一章）"
    assert data["chapter"]["target_length"] == 2600
    assert set(data["chapter"]["requirement_revision_ids"]) == {r1, r2}
    assert any("白名单" in w for w in data["warnings"])
    assert data["history"]["old_values"]["title"] == "旧章节标题"
    assert data["history"]["new_values"]["title"] == data["chapter"]["title"]
    assert data["history"]["instruction"].startswith("把重点难点")
    assert data["body_needs_recheck"] is True

    detail = as_alice.get(f"/api/v1/chapter-revisions/{rev_id}").json()
    assert detail["needs_recheck"] is True
    assert detail["blocks"][0]["text"] == "旧正文"

    db = SessionLocal()
    try:
        history = (
            db.query(ChapterPlanHistory)
            .filter(ChapterPlanHistory.chapter_id == UUID(chapter))
            .all()
        )
        assert len(history) == 1
        assert history[0].instruction.startswith("把重点难点")
        assert history[0].old_values["title"] == "旧章节标题"
    finally:
        db.close()
    audits = _audits("chapter.replan")
    assert audits and audits[-1]["detail"]["body_needs_recheck"] is True

    empty = as_alice.post(f"/api/v1/chapters/{chapter}/replan", json={"instruction": ""})
    assert empty.status_code == 422 and empty.json()["code"] == "INSTRUCTION_REQUIRED"


def test_delete_chapter_with_plan_history_refused(as_alice, project, install_stub):
    req = _req(project, "要求")
    chapter = _chapter(project, [req])
    install_stub(
        {
            "title": "重做后的章节",
            "objective": "目标",
            "target_length": 1800,
            "requirement_revision_ids": [req],
            "covers_scoring_ids": [],
        }
    )
    ok = as_alice.post(
        f"/api/v1/chapters/{chapter}/replan", json={"instruction": "改标题"}
    )
    assert ok.status_code == 200, ok.text
    blocked = as_alice.delete(f"/api/v1/chapters/{chapter}")
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "CHAPTER_HAS_HISTORY"


# ---------------------------------------------------------------------------
# B4. 按意见重写单个 block
# ---------------------------------------------------------------------------


def _regen_fixture(project):
    block = _block(project, "本标段综合治理河长为21.50km，服务期为30日历天。")
    req = _req(project, "综合治理河长21.50km，服务期30日历天", source_ids=[block])
    f1 = _fact(project, "project_scale", "21.50", unit="km", status="confirmed", source_ids=[block])
    f2 = _fact(project, "service_duration", "30", unit="日历天", status="confirmed", source_ids=[block])
    chapter = _chapter(project, [req])
    blocks = [
        {"id": "b1", "type": "heading", "level": 2, "text": "项目理解"},
        {
            "id": "b2",
            "type": "paragraph",
            "text": "本标段综合治理河长为21.50km，服务期为30日历天。",
        },
        {"id": "b3", "type": "paragraph", "text": "拟先复核基础资料。"},
    ]
    claims = [
        {
            "id": "c1",
            "block_id": "b2",
            "quote": "本标段综合治理河长为21.50km，服务期为30日历天。",
            "claim_type": "project_fact",
            "source_ids": [block],
            "fact_refs": [f1, f2],
        },
        {
            "id": "c2",
            "block_id": "b3",
            "quote": "拟先复核基础资料。",
            "claim_type": "proposed_method",
            "source_ids": [],
            "fact_refs": [],
        },
    ]
    snapshot = {
        "requirement_revision_ids": [req],
        "fact_revision_ids": [f1, f2],
        "source_block_ids": [block],
    }
    rev = _revision(project, chapter, blocks, claims=claims, snapshot=snapshot)
    return block, req, f1, f2, chapter, rev


def test_block_regenerate_only_target_and_version_plus_one(as_alice, project, install_stub):
    block, req, f1, f2, chapter, rev = _regen_fixture(project)
    new_text = "本标段综合治理河长为21.50km，服务期为30日历天，拟增加质量控制措施。"
    stub = install_stub(
        {
            "block": {"id": "b2", "type": "paragraph", "text": new_text},
            "claims": [
                {
                    "id": "c9",
                    "block_id": "b2",
                    "quote": new_text,
                    # D17：新句是在原文基础上的概括，标 paraphrase，不冒充逐字引文
                    "quote_type": "paraphrase",
                    "claim_type": "project_fact",
                    "source_ids": [block],
                    "fact_refs": [f1, f2],
                }
            ],
            "open_questions": [],
        }
    )
    resp = as_alice.post(
        f"/api/v1/chapter-revisions/{rev}/blocks/b2/regenerate",
        json={"instruction": "写得更简洁，补充质量控制措施"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    new_rev = data["revision"]
    assert new_rev["revision"] == 2
    assert new_rev["base_revision"] == 1
    assert new_rev["blocks"][0] == {
        "id": "b1",
        "type": "heading",
        "level": 2,
        "text": "项目理解",
    }
    assert new_rev["blocks"][1]["text"] == new_text
    assert new_rev["blocks"][2]["text"] == "拟先复核基础资料。"
    assert data["block"]["text"] == new_text
    assert data["previous_block"]["text"].startswith("本标段综合治理")
    assert [c["block_id"] for c in new_rev["claims"]] == ["b2", "b3"]
    assert new_rev["claims"][0]["source_ids"] == [block]
    assert new_rev["claims"][0]["quote_type"] == "paraphrase"
    assert data["issues"] == [] and data["open_questions"] == []
    assert "写得更简洁，补充质量控制措施" in stub.calls[0]["messages"][0]["content"]

    old = as_alice.get(f"/api/v1/chapter-revisions/{rev}").json()
    assert old["revision"] == 1
    assert old["blocks"][1]["text"].startswith("本标段综合治理河长为21.50km，服务期为30日历天。")
    assert old["claims"][0]["id"] == "c1"
    audits = _audits("chapter.block.regenerate")
    assert audits and audits[-1]["detail"]["instruction"] == "写得更简洁，补充质量控制措施"
    assert audits[-1]["detail"]["block_id"] == "b2"
    assert audits[-1]["detail"]["new_revision"] == 2


def test_block_regenerate_redacts_fabricated_and_filters_invalid_refs(
    as_alice, project, install_stub
):
    block, req, f1, f2, chapter, rev = _regen_fixture(project)
    fake_source = str(uuid4())
    fake_fact = str(uuid4())
    stub = install_stub(
        {
            "block": {
                "id": "b2",
                "type": "paragraph",
                "text": "拟投入人员12人，确保工期99999天完成。",
            },
            "claims": [
                {
                    "id": "c9",
                    "block_id": "b2",
                    "quote": "拟投入人员12人，确保工期99999天完成。",
                    "claim_type": "proposed_method",
                    "source_ids": [fake_source],
                    "fact_refs": [fake_fact],
                }
            ],
            "open_questions": [],
        }
    )
    resp = as_alice.post(
        f"/api/v1/chapter-revisions/{rev}/blocks/b2/regenerate",
        json={"instruction": "补充人员和工期"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    text = data["revision"]["blocks"][1]["text"]
    assert "99999" not in text and "12" not in text
    assert "【待核实】" in text
    codes = {i["code"] for i in data["issues"]}
    assert "FABRICATED_NUMBER" in codes
    assert "INVALID_SOURCE_ID" in codes and "INVALID_FACT_REF" in codes
    # 目标 block 的新 claim 被丢弃；其他 block 的旧 claim 原样保留
    assert [c["block_id"] for c in data["revision"]["claims"]] == ["b3"]
    assert data["revision"]["claims"][0]["id"] == "c2"
    assert fake_source not in json.dumps(data["revision"]["claims"])
    assert fake_fact not in json.dumps(data["revision"]["claims"])
    assert "补充人员和工期" in stub.calls[0]["messages"][0]["content"]


def test_block_regenerate_conflict_permission_and_instruction(
    as_alice, as_bob, project, install_stub
):
    block, req, f1, f2, chapter, rev1 = _regen_fixture(project)
    # 造一个更新的 v2，v1 不再是 latest
    rev2 = _revision(
        project,
        chapter,
        [{"id": "b1", "type": "paragraph", "text": "v2 内容"}],
        revision=2,
    )
    install_stub()
    conflict = as_alice.post(
        f"/api/v1/chapter-revisions/{rev1}/blocks/b1/regenerate",
        json={"instruction": "改一下"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "REVISION_CONFLICT"
    assert conflict.json()["details"]["current_revision"] == 2

    missing = as_alice.post(
        f"/api/v1/chapter-revisions/{rev2}/blocks/nope/regenerate",
        json={"instruction": "改一下"},
    )
    assert missing.status_code == 404 and missing.json()["code"] == "BLOCK_NOT_FOUND"

    empty = as_alice.post(
        f"/api/v1/chapter-revisions/{rev2}/blocks/b1/regenerate",
        json={"instruction": "  "},
    )
    assert empty.status_code == 422 and empty.json()["code"] == "INSTRUCTION_REQUIRED"

    _add_member(project, role="reviewer", user_id=USER_BOB)
    denied = as_bob.post(
        f"/api/v1/chapter-revisions/{rev2}/blocks/b1/regenerate",
        json={"instruction": "改一下"},
    )
    assert denied.status_code == 403


def test_chapter_generate_with_instruction_in_prompt_and_audit(
    as_alice, project, install_stub
):
    block = _block(project, "本标段综合治理河长为21.50km，服务期为30日历天。")
    req = _req(project, "综合治理河长21.50km，服务期30日历天", source_ids=[block])
    fact = _fact(project, "project_scale", "21.50", unit="km", status="confirmed", source_ids=[block])
    chapter = _chapter(project, [req])
    output = {
        "blocks": [
            {"id": "b1", "type": "paragraph", "text": "本标段综合治理河长为21.50km。"}
        ],
        "claims": [
            {
                "id": "c1",
                "block_id": "b1",
                "quote": "本标段综合治理河长为21.50km。",
                "claim_type": "project_fact",
                "source_ids": [block],
                "fact_refs": [fact],
            }
        ],
        "open_questions": [],
        "requirement_responses": [
            {"requirement_id": req, "block_ids": ["b1"], "coverage": "addressed", "note": "ok"}
        ],
    }
    stub = install_stub(output)
    resp = as_alice.post(
        f"/api/v1/chapters/{chapter}/generate",
        json={"instruction": "写得更简洁，突出响应速度"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["revision"]["revision"] == 1
    assert data["revision"]["input_snapshot"]["instruction"] == "写得更简洁，突出响应速度"
    assert "写得更简洁，突出响应速度" in stub.calls[0]["messages"][0]["content"]
    audits = _audits("chapter.generate")
    assert audits and audits[-1]["detail"]["instruction"] == "写得更简洁，突出响应速度"


# ---------------------------------------------------------------------------
# B5. P02 当前页按意见重新识别
# ---------------------------------------------------------------------------


def test_page_rerecognize_updates_block_and_marks_refs(
    as_alice, project, install_stub, monkeypatch
):
    block = _block(project, "旧识别文本：服务期为 30 日历天。")
    req = _req(project, "服务期 30 日历天", source_ids=[block])
    fact = _fact(project, "service_duration", "30", unit="日历天", source_ids=[block])

    monkeypatch.setattr(
        rr, "_pdf_page_text", lambda content, page_no: ("服务期为 45 日历天。", None)
    )
    monkeypatch.setattr("app.storage.open_object", lambda key: b"%PDF-1.4 stub")
    stub = install_stub({"text": "服务期为 45 日历天。", "notes": ["修正天数"]})

    resp = as_alice.post(
        f"/api/v1/source-blocks/{block}/rerecognize",
        json={"instruction": "这一页的服务期应为 45 日历天，请按原文修正"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["changed"] is True
    assert data["mode"] == "pypdf"
    assert data["new_text"] == "服务期为 45 日历天。"
    assert data["requirements_marked"] == 1
    assert data["facts_marked"] == 1
    assert data["usage"]["input_tokens"] == 111
    assert _db_row(RequirementRevision, req).needs_recheck is True
    assert _db_row(FactRevision, fact).needs_recheck is True

    db = SessionLocal()
    try:
        from app.models import SourceBlock, SourceBlockCorrection

        row = db.query(SourceBlock).filter(SourceBlock.id == UUID(block)).first()
        assert row.text == "服务期为 45 日历天。"
        assert row.extraction_quality == "corrected"
        corrections = (
            db.query(SourceBlockCorrection)
            .filter(SourceBlockCorrection.block_id == UUID(block))
            .all()
        )
        assert len(corrections) == 1
        assert corrections[0].old_text.startswith("旧识别文本")
        assert "服务期应为 45" in (corrections[0].reason or "")
    finally:
        db.close()
    audits = _audits("source_block.rerecognize")
    assert audits and audits[-1]["detail"]["mode"] == "pypdf"
    assert audits[-1]["detail"]["instruction"].startswith("这一页")
    assert stub.calls and "这一页的服务期应为 45" in stub.calls[0]["messages"][0]["content"]

    empty = as_alice.post(
        f"/api/v1/source-blocks/{block}/rerecognize", json={"instruction": ""}
    )
    assert empty.status_code == 422 and empty.json()["code"] == "INSTRUCTION_REQUIRED"
