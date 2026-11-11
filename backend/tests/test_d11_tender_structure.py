"""D11 验收测试：招标文件结构提取 + 结构优先目录 + 一键生成全部章节。

LLM 全部 stub（monkeypatch），不访问真实网关；SQLite / PostgreSQL(bid_poc_test) 双库可跑。
"""
import json
from uuid import UUID, uuid4

import pytest

from app.db import SessionLocal
from app.llm import LLMError
from app.models import (
    AuditEvent,
    Chapter,
    ChapterRevision,
    Document,
    DocumentVersion,
    ParseRun,
    RequirementRevision,
    SourceBlock,
)
from app.seed import TENANT_DEMO, USER_BOB
from app.services import chapter_generation as cg
from app.services import outline_plan as op
from app.services import tender_structure

from tests.test_d8_chapters import StubLLM, _add_member, _chapter, _req
from tests.test_d9_outline_and_regen import _simple_plan


@pytest.fixture()
def install_stub(monkeypatch):
    def _install(*outputs):
        stub = StubLLM(outputs)
        monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: stub)
        return stub

    return _install


@pytest.fixture()
def project(as_alice):
    resp = as_alice.post(
        "/api/v1/projects",
        json={"name": "D11测试项目", "engineering_type": "river", "service_stage": "初步设计"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]

S1_SCORING_TEXT = """第三章 评标办法（综合评估法）
2.2.4 评分标准
2.2.4（2） 勘察设计方案（30.00 分）
勘察设计组织机构设
置及岗位职责
组织机构健全得 2-1.4 分，其它得 1.3-0.8分；
岗位职责明确、人员配备齐全得 2-1.4 分，其它得 1.3-0.8分；
工作机制能有效运作得 2-1.4 分，其它得 1.3-0.8分。
勘察设计方案
内容完整、符合规范要求，满足招标要求和工程需要得 4-2.8 分，其它得 2.7-1.6分；
方案科学、合理、完整、可操作性强得 4-2.8 分，其它得 2.7-1.6分；
勘察设备配置合理、齐全得 4-2.8 分，其它得 2.7-1.6 分；
质量保证措施
质量保证体系健全、有效得 2-1.4 分，其它得 1.3-0.8 分；
质量控制措施科学合理得 2-1.4 分，其它得 1.3-0.8分。
进度保证措施
进度合理、可操作性强得 2-1.4 分，其它得 1.3-0.8分；
保障措施合理、有力得 2-1.4 分，其它得 1.3-0.8分。
勘察设计工作重点、难点分析
对本工程的勘察设计工作重点、难点分析准确、到位得 2-1.4 分，其它得 1.3-0.8分；
相应对策合理、可操作性强得 2-1.4 分，其它得 1.3-0.8分。
2.2.4（3） 投标报价（20.00 分）
报价得分=投标报价满分-|（投标人报价-评标基准价）/评标基准价|×100×1
"""

S1_FORMAT_TEXT = """第七章 投标文件格式
七、勘察设计方案
勘察设计方案应包括（但不限于）下列内容：
一、工程概况；
二、勘察设计范围、勘察设计内容；
三、勘察设计依据、勘察设计工作目标；
四、勘察设计机构设置（框图）、岗位职责；
五、勘察设计说明和勘察设计方案；
六、拟投入的勘察设计人员；
七、勘察设计质量、进度、保密等保证措施；
八、勘察设计安全保证措施；
九、勘察设计工作重点、难点分析；
十、对本工程勘察设计的合理化建议。
"""

# D15：S1_FORMAT_TEXT 里同时有“勘察设计方案应包括下列内容”的方案内容清单，
# 因此结构优先目录会以清单 10 项作为一级章节（原文顺序），不再按 5 个评分项拆章。
EXPECTED_CONTENTS = [
    "工程概况",
    "勘察设计范围、勘察设计内容",
    "勘察设计依据、勘察设计工作目标",
    "勘察设计机构设置（框图）、岗位职责",
    "勘察设计说明和勘察设计方案",
    "拟投入的勘察设计人员",
    "勘察设计质量、进度、保密等保证措施",
    "勘察设计安全保证措施",
    "勘察设计工作重点、难点分析",
    "对本工程勘察设计的合理化建议",
]

# 只有投标文件格式章节、没有方案内容清单的样本，用于验证“回退模型规划”仍可用
S1_FORMAT_ONLY_TEXT = """第七章 投标文件格式
五、勘察设计说明和勘察设计方案；
六、拟投入的勘察设计人员；
七、勘察设计质量、进度、保密等保证措施；
八、勘察设计安全保证措施；
九、勘察设计工作重点、难点分析；
十、对本工程勘察设计的合理化建议。
"""

EXPECTED_SCORING = [
    "勘察设计组织机构设置及岗位职责",
    "勘察设计方案",
    "质量保证措施",
    "进度保证措施",
    "勘察设计工作重点、难点分析",
]
EXPECTED_FORMAT = [
    "勘察设计说明和勘察设计方案",
    "拟投入的勘察设计人员",
    "勘察设计质量、进度、保密等保证措施",
    "勘察设计安全保证措施",
    "勘察设计工作重点、难点分析",
    "对本工程勘察设计的合理化建议",
]

LONG_TEXT = "本项目将按照招标文件要求组织勘察设计工作，明确岗位职责与质量责任，落实进度计划与安全保障措施，确保成果满足规范与发包人要求。" * 45


def _multi_page_block(pid, pages: dict[int, str], *, role="tender", title="S1式招标文件.pdf"):
    """一个文档版本、多页文本，用于验证跨页提取与来源页。"""
    db = SessionLocal()
    try:
        doc = Document(
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            role=role,
            title=title,
            classification="local_only",
        )
        db.add(doc)
        db.flush()
        ver = DocumentVersion(
            tenant_id=TENANT_DEMO,
            document_id=doc.id,
            revision=1,
            original_filename=title,
            object_key=f"test/{uuid4()}.pdf",
            sha256="c" * 64,
            size_bytes=sum(len(text.encode("utf-8")) for text in pages.values()),
            mime="application/pdf",
        )
        db.add(ver)
        db.flush()
        run = ParseRun(
            tenant_id=TENANT_DEMO,
            document_version_id=ver.id,
            parser_id="stub",
            parser_version="1",
            status="succeeded",
            total_pages=len(pages),
            parsed_pages=len(pages),
        )
        db.add(run)
        db.flush()
        for page_no, text in pages.items():
            db.add(
                SourceBlock(
                    tenant_id=TENANT_DEMO,
                    parse_run_id=run.id,
                    document_version_id=ver.id,
                    page_no=page_no,
                    block_type="page",
                    text=text,
                    content_sha256="d" * 64,
                )
            )
        db.commit()
        return str(doc.id)
    finally:
        db.close()


def _seed_structure_project(project):
    _multi_page_block(project, {2: S1_SCORING_TEXT, 3: S1_FORMAT_TEXT})
    reqs = {}
    reqs["org_scoring"] = _req(
        project, "组织机构健全得 2-1.4 分，其它得 1.3-0.8分；", category="scoring", score="2"
    )
    reqs["org_duty"] = _req(
        project, "岗位职责明确、人员配备齐全得2-1.4分，其它得 1.3-0.8分", category="scoring", score="2"
    )
    reqs["org_mech"] = _req(
        project, "工作机制能有效运作得 2-1.4 分，其它得 1.3-0.8分。", category="scoring", score="2"
    )
    reqs["scheme"] = _req(
        project, "勘察设计方案内容完整、符合规范要求，满足招标要求得 4-2.8 分。", category="scoring", score="4"
    )
    reqs["quality"] = _req(
        project, "质量保证体系健全、有效得 2-1.4分，其它得 1.3-0.8 分", category="scoring", score="2"
    )
    reqs["schedule"] = _req(
        project, "进度合理、可操作性强得 2-1.4 分，其它得 1.3-0.8分", category="scoring", score="2"
    )
    reqs["difficulty"] = _req(
        project,
        "对本工程的勘察设计工作重点、难点分析准确、到位得 2-1.4 分，其它得 1.3-0.8分",
        category="scoring",
        score="2",
    )
    reqs["personnel"] = _req(
        project, "拟投入的勘察设计人员应明确项目负责人、专业负责人及岗位职责。", category="personnel"
    )
    reqs["progress_req"] = _req(
        project, "勘察设计服务期限 30 日历天，应编制进度计划并明确关键节点。", category="schedule"
    )
    reqs["quality_req"] = _req(
        project, "质量标准符合国家现行规程规范和标准，执行校审与成果审查。", category="service"
    )
    reqs["safety_req"] = _req(
        project, "勘察设计文件必须保证工程质量和施工安全，提出安全生产措施建议。", category="service"
    )
    reqs["secret_req"] = _req(project, "投标人应做好保密工作，不得泄露项目资料。", category="format")
    reqs["suggest_req"] = _req(project, "投标人可提出合理化建议。", category="format")
    return reqs


def _audits(action):
    db = SessionLocal()
    try:
        rows = (
            db.query(AuditEvent)
            .filter(AuditEvent.action == action)
            .order_by(AuditEvent.created_at)
            .all()
        )
        return [{"id": str(r.id), "detail": r.detail or {}} for r in rows]
    finally:
        db.close()


def _make_chapter(
    pid,
    requirement_ids,
    *,
    title,
    order_no,
    level=1,
    parent_id=None,
    section_key=None,
    source=None,
):
    db = SessionLocal()
    try:
        row = Chapter(
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            title=title,
            level=level,
            order_no=order_no,
            parent_id=UUID(parent_id) if parent_id else None,
            objective=f"{title}的目标说明。",
            requirement_revision_ids=requirement_ids,
            target_length=op.LEVEL1_TARGET_LENGTH if level == 1 else op.LEVEL2_TARGET_LENGTH,
            status="draft",
            archived=False,
            section_key=section_key,
            source=source,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return str(row.id)
    finally:
        db.close()


def _chapter_output(req_ids, text=LONG_TEXT):
    return {
        "blocks": [
            {"id": "b1", "type": "heading", "level": 2, "text": "总体方案"},
            {"id": "b2", "type": "paragraph", "text": text},
        ],
        "claims": [],
        "open_questions": [],
        "requirement_responses": [
            {"requirement_id": rid, "block_ids": ["b2"], "coverage": "partial", "note": "已响应"}
            for rid in req_ids
        ],
    }


# ---------------------------------------------------------------------------
# A. 结构提取
# ---------------------------------------------------------------------------


def test_structure_extract_s1_like_scoring_and_format(as_alice, project):
    _multi_page_block(project, {2: S1_SCORING_TEXT, 3: S1_FORMAT_TEXT})
    resp = as_alice.get(f"/api/v1/projects/{project}/structure")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["extraction"]["fallback"] is False
    assert data["document"]["page_count"] == 2
    assert [s["title"] for s in data["scoring_sections"]] == EXPECTED_SCORING
    assert [s["order"] for s in data["scoring_sections"]] == [1, 2, 3, 4, 5]
    assert [s["key"] for s in data["scoring_sections"]] == [f"scoring:{i}" for i in range(1, 6)]
    assert all(s["source_page"] == 2 for s in data["scoring_sections"])
    assert [f["title"] for f in data["format_sections"]] == EXPECTED_FORMAT
    assert [f["number"] for f in data["format_sections"]] == [5, 6, 7, 8, 9, 10]
    assert all(f["source_page"] == 3 for f in data["format_sections"])
    assert data["format_sections"][0]["key"] == "format:5"
    assert data["format_sections"][-1]["numeral"] == "十"


def test_structure_fallback_without_tender(as_alice, project):
    resp = as_alice.get(f"/api/v1/projects/{project}/structure")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["scoring_sections"] == []
    assert data["format_sections"] == []
    assert data["extraction"]["fallback"] is True
    assert data["warnings"]


def test_structure_fallback_when_no_224_marker(as_alice, project):
    _multi_page_block(project, {1: "投标文件应包含商务标和技术标，具体格式见招标文件。"})
    data = as_alice.get(f"/api/v1/projects/{project}/structure").json()
    assert data["scoring_sections"] == []
    assert data["extraction"]["fallback"] is True


# ---------------------------------------------------------------------------
# B. 结构优先目录
# ---------------------------------------------------------------------------


def test_outline_tender_structure_first(as_alice, project):
    reqs = _seed_structure_project(project)
    stub = StubLLM([])  # 若误调模型会 IndexError
    import app.services.outline_plan as op_module

    original = op_module.cg.AnthropicCompatClient
    op_module.cg.AnthropicCompatClient = lambda *a, **k: stub
    try:
        resp = as_alice.post(f"/api/v1/projects/{project}/outline:generate", json={})
    finally:
        op_module.cg.AnthropicCompatClient = original
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["mode"] == "tender_structure"
    assert stub.calls == []
    assert data["usage"]["input_tokens"] == 0

    level1 = [c for c in data["chapters"] if c["level"] == 1]
    assert [c["title"] for c in level1] == EXPECTED_CONTENTS
    assert [c["section_key"] for c in level1] == [f"content:{i}" for i in range(1, 11)]
    assert level1[0]["source"].startswith("投标文件格式 方案内容清单 第1项")
    lengths = {c['title']: c['target_length'] for c in level1}
    assert lengths['勘察设计说明和勘察设计方案'] > lengths['拟投入的勘察设计人员']
    assert all(c['target_length'] > 0 for c in level1)
    # D15：内容清单优先时不再额外拆二级小节
    assert len(data["chapters"]) == 10 and all(c["level"] == 1 for c in data["chapters"])

    by_title = {c["title"]: c for c in data["chapters"]}
    for title in EXPECTED_CONTENTS:
        assert title in by_title, title

    tender_cov = data["coverage"]["tender_structure"]
    assert tender_cov["scoring_total"] == 5
    assert tender_cov["scoring_covered"] == 5
    assert tender_cov["scoring_uncovered"] == []
    assert tender_cov["contents_total"] == 10
    assert tender_cov["contents_covered"] == 10
    assert tender_cov["contents_uncovered"] == []
    assert tender_cov["format_total"] == 6
    assert tender_cov["format_covered"] == 6
    assert tender_cov["format_uncovered"] == []
    assert data["coverage"]["outline_source"] == "tender_structure"
    assert data["coverage"]["technical_total"] >= 5
    assert data["coverage"]["technical_uncovered"] == []
    assert "目录按招标文件结构生成" in " ".join(data["warnings"])
    assert _audits("outline.generate")[-1]["detail"]["mode"] == "tender_structure"
    assert _audits("outline.generate")[-1]["detail"]["structure_scoring_total"] == 5
    assert _audits("outline.generate")[-1]["detail"]["structure_contents_total"] == 10

    listed = as_alice.get(f"/api/v1/projects/{project}/chapters").json()
    assert len([c for c in listed if c["level"] == 1]) == 10
    assert all(c["status"] == "draft" for c in listed)


def test_outline_falls_back_to_model_without_structure(as_alice, project, install_stub):
    # 有投标文件格式、但没有 2.2.4(2) 且没有方案内容清单：目录回退模型规划
    _multi_page_block(project, {3: S1_FORMAT_ONLY_TEXT})
    req = _req(project, "完成初步设计阶段勘察设计工作", category="service")
    stub = install_stub(_simple_plan(8, [req]))
    resp = as_alice.post(f"/api/v1/projects/{project}/outline:generate", json={})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["mode"] == "model"
    assert len(stub.calls) == 1
    assert any("回退" in w for w in data["warnings"])
    assert data["coverage"]["outline_source"] == "model"
    assert _audits("outline.generate")[-1]["detail"]["mode"] == "standard"
    prompt = stub.calls[0]["messages"][0]["content"]
    assert "投标文件格式" in prompt
    assert "拟投入的勘察设计人员" in prompt
    assert "对本工程勘察设计的合理化建议" in prompt


# ---------------------------------------------------------------------------
# C. 一键生成全部章节
# ---------------------------------------------------------------------------


def _setup_generate_all(as_alice, project):
    req = _req(project, "完成初步设计阶段勘察设计工作，明确质量与进度要求。", status="confirmed")
    ids = []
    for index, title in enumerate(["组织机构", "勘察设计方案", "质量保证措施"], start=1):
        chapter_id = _make_chapter(
            project,
            [req],
            title=title,
            order_no=index,
            section_key=f"scoring:{index}",
            source=f"评标办法 2.2.4(2) 第{index}项",
        )
        _make_chapter(
            project,
            [req],
            title=f"{title}子项",
            order_no=1,
            level=2,
            parent_id=chapter_id,
            section_key=f"scoring:{index}:sub:1",
            source="参考历史方案结构",
        )
        ids.append(chapter_id)
    return req, ids


def test_generate_all_success_versions_and_stats(as_alice, project, install_stub):
    req, ids = _setup_generate_all(as_alice, project)
    # 第 1 章先有 v1，验证生成后 v2、旧版保留
    db = SessionLocal()
    try:
        db.add(
            ChapterRevision(
                tenant_id=TENANT_DEMO,
                chapter_id=UUID(ids[0]),
                revision=1,
                content_json={"blocks": [{"id": "b1", "type": "paragraph", "text": "旧正文"}]},
                input_snapshot={},
                model="stub",
                prompt_version="old",
                status="draft",
                source_state="none",
                issues=[],
                open_questions=[],
            )
        )
        db.commit()
    finally:
        db.close()

    stub = install_stub(
        _chapter_output([req]),
        _chapter_output([req]),
        _chapter_output([req]),
    )
    resp = as_alice.post(f"/api/v1/projects/{project}/chapters:generate-all", json={})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["total"] == 3 and data["succeeded"] == 3 and data["failed"] == 0
    assert data["auto_confirmed"] is False
    assert [c["chapter_id"] for c in data["chapters"]] == ids
    assert data["chapters"][0]["revision"] == 2
    assert data["chapters"][1]["revision"] == 1
    assert cg.MIN_CHAPTER_WORDS <= data["chapters"][0]["word_count"] <= cg.MAX_CHAPTER_WORDS
    assert data["chapters"][0]["length_ok"] is True
    assert data["chapters"][0]["issue_count"] == 0
    assert data["chapters"][0]["citation_count"] == 0
    assert data["chapters"][0]["fact_ref_count"] == 0
    assert data["chapters"][0]["input_tokens"] == 111
    assert data["usage"]["input_tokens"] == 333
    assert len(stub.calls) == 3

    prompt = stub.calls[0]["messages"][0]["content"]
    assert "本章二级小节" in prompt
    assert "组织机构子项" in prompt
    assert "2080~4480" in prompt  # target 3200; no universal length quota
    assert "第 1 章" not in prompt  # 标题不编号，避免模型自造章节号
    assert stub.calls[0]["thinking"] is False
    assert stub.calls[0]["max_tokens"] == cg.CHAPTER_MAX_TOKENS

    # 章节仍是草稿，不自动确认；版本都是 draft
    chapters = as_alice.get(f"/api/v1/projects/{project}/chapters").json()
    assert all(c["status"] == "draft" for c in chapters)
    revisions = as_alice.get(f"/api/v1/chapters/{ids[0]}/revisions").json()
    assert [r["revision"] for r in revisions] == [2, 1]
    assert all(r["status"] == "draft" for r in revisions)
    assert revisions[-1]["input_snapshot"] == {}
    audit = _audits("project.chapters.generate_all")[-1]["detail"]
    assert audit["total"] == 3 and audit["succeeded"] == 3
    assert audit["chapters"][0]["revision"] == 2


def test_generate_all_continues_after_one_failure(as_alice, project, install_stub):
    req, _ = _setup_generate_all(as_alice, project)
    install_stub(
        _chapter_output([req]),
        LLMError("LLM_NETWORK_ERROR", "模型网关连接失败：ConnectError"),
        LLMError("LLM_NETWORK_ERROR", "模型网关连接失败：ConnectError"),
        _chapter_output([req]),
    )
    resp = as_alice.post(f"/api/v1/projects/{project}/chapters:generate-all", json={})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["total"] == 3
    assert data["succeeded"] == 2 and data["failed"] == 1
    failed = [item for item in data["chapters"] if item["status"] == "failed"]
    assert len(failed) == 1
    assert failed[0]["order_no"] == 2
    assert failed[0]["error_code"] == "LLM_NETWORK_ERROR"
    assert "连接失败" in failed[0]["error"]
    assert data["warnings"]
    audit = _audits("project.chapters.generate_all")[-1]["detail"]
    assert audit["failed"] == 1
    assert audit["chapters"][1]["error_code"] == "LLM_NETWORK_ERROR"


def test_generate_all_subset_retry_permission_and_validation(
    as_alice, as_bob, project, install_stub
):
    req, ids = _setup_generate_all(as_alice, project)
    stub = install_stub(_chapter_output([req]))
    subset = as_alice.post(
        f"/api/v1/projects/{project}/chapters:generate-all",
        json={"chapter_ids": [ids[1]]},
    )
    assert subset.status_code == 200, subset.text
    assert subset.json()["total"] == 1
    assert subset.json()["chapters"][0]["chapter_id"] == ids[1]
    assert len(stub.calls) == 1

    invalid = as_alice.post(
        f"/api/v1/projects/{project}/chapters:generate-all",
        json={"chapter_ids": [str(uuid4())]},
    )
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "CHAPTER_NOT_LEVEL1"

    empty_ids = as_alice.post(
        f"/api/v1/projects/{project}/chapters:generate-all",
        json={"chapter_ids": []},
    )
    assert empty_ids.status_code == 422
    assert empty_ids.json()["code"] == "CHAPTER_IDS_EMPTY"

    _add_member(project, role="reviewer", user_id=USER_BOB)
    denied = as_bob.post(f"/api/v1/projects/{project}/chapters:generate-all", json={})
    assert denied.status_code == 403

    # 没有一级章节 → 409
    empty = as_alice.post(
        "/api/v1/projects",
        json={"name": "空目录项目", "engineering_type": "river", "service_stage": "初步设计"},
    ).json()
    no_outline = as_alice.post(
        f"/api/v1/projects/{empty['id']}/chapters:generate-all", json={}
    )
    assert no_outline.status_code == 409
    assert no_outline.json()["code"] == "NO_OUTLINE"


def test_chapter_length_out_of_range_flagged(as_alice, project, install_stub):
    req = _req(project, "完成初步设计阶段勘察设计工作。", status="confirmed")
    chapter_id = _make_chapter(
        project,
        [req],
        title="短章节",
        order_no=1,
        section_key="scoring:1",
        source="评标办法 2.2.4(2) 第1项",
    )
    stub = install_stub(
        {
            "blocks": [{"id": "b1", "type": "paragraph", "text": "内容太短。"}],
            "claims": [],
            "open_questions": [],
            "requirement_responses": [
                {"requirement_id": req, "block_ids": ["b1"], "coverage": "partial", "note": "短"}
            ],
        }
    )
    resp = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    codes = {item["code"] for item in data["issues"]}
    assert "CHAPTER_LENGTH_OUT_OF_RANGE" in codes
    assert data["revision"]["source_state"] == "needs_check"
    assert data["revision"]["word_count"] < cg.MIN_CHAPTER_WORDS
    assert any("目标区间" in warning for warning in data["warnings"])
    assert stub.calls[0]["max_tokens"] == cg.CHAPTER_MAX_TOKENS

    # 旧目录章节（无 section_key）不做长度拦截，避免影响 D8/D9 行为
    old_chapter = _make_chapter(project, [req], title="旧章节", order_no=2)
    stub2 = install_stub(
        {
            "blocks": [{"id": "b1", "type": "paragraph", "text": "旧章节短内容。"}],
            "claims": [],
            "open_questions": [],
            "requirement_responses": [
                {"requirement_id": req, "block_ids": ["b1"], "coverage": "partial", "note": "短"}
            ],
        }
    )
    old = as_alice.post(f"/api/v1/chapters/{old_chapter}/generate")
    assert old.status_code == 200, old.text
    assert "CHAPTER_LENGTH_OUT_OF_RANGE" not in {i["code"] for i in old.json()["issues"]}
    assert len(stub2.calls) == 1
