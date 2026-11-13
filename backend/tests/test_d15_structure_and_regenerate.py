"""D15 验收测试：方案内容清单提取 + 编号泛化 + LLM fallback + 目录锚点并集 + 整目录重新生成。

LLM 全部 stub（monkeypatch），不访问真实网关；SQLite / PostgreSQL(bid_poc_test) 双库可跑。
"""
import json
from uuid import UUID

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
    SourceBlock,
)
from app.seed import TENANT_DEMO
from app.services import chapter_generation as cg
from app.services import outline_plan as op
from app.services import tender_structure as ts

from tests.test_d8_chapters import StubLLM, _req
from tests.test_d11_tender_structure import _make_chapter, _multi_page_block

S2_CONTENTS_TEXT = """第七章 投标文件格式
七、勘察设计方案
勘察设计方案应包括（但不限于）下列内容：
1、工程概况；
2、勘察设计范围、勘察设计内容；
3、勘察设计依据、勘察设计工作目标；
4、勘察设计机构设置（框图） 、岗位职责；
5、勘察设计说明和勘察设计方案；
6、拟投入的勘察设计人员；
7、勘察设计质量、进度、保密等保证措施；
8、勘察设计安全保证措施；
9、勘察设计工作重点、难点分析；
10、对本工程勘察设计的合理化建议。
八、其他资料
"""

S2_CONTENTS = [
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

NUMERAL_TEXT = """第七章 投标文件格式
七、总体设计方案；
八、组织机构；
九、质量保证措施；
十、进度保证措施；
十一、安全保证措施；
十二、合理化建议。
"""

ONE_SCORING_TEXT = """第三章 评标办法（综合评估法）
2.2.4 评分标准
2.2.4（2） 勘察设计方案（30.00 分）
勘察设计方案内容完整、符合规范要求，满足招标需要得 4 分。
本项满分 30 分，按评分标准逐项打分，评委独立评分后取平均分；
评分标准中的分值区间由评标委员会根据投标文件响应情况集体认定。
其他评审因素包括投标人业绩、人员配置、后续服务承诺等，具体以评标办法前附表为准；
投标人应按照招标文件要求编制技术方案，不得缺项漏项，否则按评分标准扣分处理。
"""


@pytest.fixture()
def project(as_alice):
    resp = as_alice.post(
        "/api/v1/projects",
        json={"name": "D15测试项目", "engineering_type": "river", "service_stage": "初步设计"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


@pytest.fixture()
def install_stub(monkeypatch):
    def _install(*outputs):
        stub = StubLLM(outputs)
        monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: stub)
        return stub

    return _install


@pytest.fixture()
def install_structure_stub(monkeypatch):
    def _install(*outputs):
        stub = StubLLM(outputs)
        monkeypatch.setattr(ts, "AnthropicCompatClient", lambda *a, **k: stub)
        monkeypatch.setattr(ts, "_llm_fallback_enabled", lambda: True)
        return stub

    return _install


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


def _project_obj(pid):
    from app.models import Project

    db = SessionLocal()
    try:
        return db.query(Project).filter(Project.id == UUID(pid)).first()
    finally:
        db.close()


def _active_chapters(pid):
    return cg.active_chapters(SessionLocal(), UUID(pid))


def _add_revision(chapter_id, text="旧正文"):
    db = SessionLocal()
    try:
        row = ChapterRevision(
            tenant_id=TENANT_DEMO,
            chapter_id=UUID(chapter_id),
            revision=1,
            content_json={"blocks": [{"id": "b1", "type": "paragraph", "text": text}]},
            input_snapshot={},
            model="stub",
            prompt_version="d15-test",
            status="draft",
            source_state="none",
            issues=[],
            open_questions=[],
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return str(row.id)
    finally:
        db.close()


# ---------------------------------------------------------------------------
# A. 方案内容清单 + 编号泛化
# ---------------------------------------------------------------------------


def test_scheme_contents_s2_arabic_list(as_alice, project):
    _multi_page_block(project, {126: S2_CONTENTS_TEXT})
    data = as_alice.get(f"/api/v1/projects/{project}/structure").json()
    assert data["extraction_method"] == "rules"
    assert data["extraction"]["contents_count"] == 10
    assert [item["title"] for item in data["scheme_contents"]] == S2_CONTENTS
    assert [item["order"] for item in data["scheme_contents"]] == list(range(1, 11))
    assert [item["key"] for item in data["scheme_contents"]] == [
        f"content:{i}" for i in range(1, 11)
    ]
    assert all(item["source_page"] == 126 for item in data["scheme_contents"])
    assert data["scheme_contents"][0]["quote"].startswith("1、工程概况")
    assert data["scoring_sections"] == []
    assert data["format_sections"] == []


def test_format_numeral_supports_1_to_20(as_alice, project):
    _multi_page_block(project, {10: NUMERAL_TEXT})
    data = as_alice.get(f"/api/v1/projects/{project}/structure").json()
    assert [item["number"] for item in data["format_sections"]] == [7, 8, 9, 10, 11, 12]
    assert [item["numeral"] for item in data["format_sections"]] == [
        "七",
        "八",
        "九",
        "十",
        "十一",
        "十二",
    ]
    assert [item["title"] for item in data["format_sections"]] == [
        "总体设计方案",
        "组织机构",
        "质量保证措施",
        "进度保证措施",
        "安全保证措施",
        "合理化建议",
    ]


def test_format_skips_toc_and_verbose_usage_lists(as_alice, project):
    toc = """目  录
一、投标函及投标函附录
二、法定代表人身份证明
三、联合体协议书
四、投标保证金
五、勘察设计费用清单
六、资格审查资料
七、勘察设计方案
八、其他资料
"""
    _multi_page_block(project, {106: toc})
    data = as_alice.get(f"/api/v1/projects/{project}/structure").json()
    assert data["format_sections"] == []


# ---------------------------------------------------------------------------
# A2. LLM 辅助提取 fallback
# ---------------------------------------------------------------------------


def test_llm_fallback_grounding_merge_and_dedupe(as_alice, project, install_structure_stub):
    page = (
        "第三章 评标办法 2.2.4（2） 勘察设计方案（30 分）\n"
        "勘察设计方案内容完整、符合规范要求，满足招标需要得 4 分。\n"
        "投标文件格式 七、勘察设计方案\n"
        "组织机构健全得 2 分，岗位职责明确得 2 分。\n六、拟投入的勘察设计人员\n"
        "方案编制内容：1、工程概况；2、勘察设计范围与内容。\n"
    )
    _multi_page_block(project, {5: page})
    stub = install_structure_stub(
        {
            "scoring_sections": [
                {"title": "勘察设计方案", "quote": "勘察设计方案内容完整、符合规范要求"},
                {"title": "组织机构", "quote": "组织机构健全得 2 分"},
                {"title": "编造评分项", "quote": "招标文件里根本不存在的原文"},
            ],
            "format_sections": [
                {"title": "拟投入的勘察设计人员", "quote": "六、拟投入的勘察设计人员"},
                {"title": "虚构人员章节", "quote": "岗位职责明确得 2 分"}
            ],
            "scheme_contents": [
                {"title": "工程概况", "quote": "1、工程概况"},
                {"title": "勘察设计范围与内容", "quote": "2、勘察设计范围与内容"},
            ],
        }
    )
    data = as_alice.get(f"/api/v1/projects/{project}/structure").json()
    assert data["extraction_method"] == "rules+llm"
    assert len(stub.calls) == 1
    assert stub.calls[0]["thinking"] is False
    # 规则法本身也能从“应包括下列内容”拿到 2 项；LLM 的重复项被去重
    assert [item["title"] for item in data["scheme_contents"]] == [
        "工程概况",
        "勘察设计范围与内容",
    ]
    # 规则命中 1 个评分项 + LLM 补充 1 个（表头/编造项被丢弃）
    titles = [item["title"] for item in data["scoring_sections"]]
    assert "组织机构" in titles
    assert "编造评分项" not in titles
    assert titles.count("勘察设计方案") == 1
    assert any("quote 未能回链到原文页" in warning for warning in data["warnings"])
    assert data["format_sections"][0]["title"] == "拟投入的勘察设计人员"
    assert len(data['format_sections']) == 1


def test_llm_fallback_exception_keeps_rules(as_alice, project, install_structure_stub):
    _multi_page_block(project, {5: ONE_SCORING_TEXT})
    install_structure_stub(LLMError("LLM_NETWORK_ERROR", "模型网关连接失败：ConnectError"))
    data = as_alice.get(f"/api/v1/projects/{project}/structure").json()
    assert data["extraction_method"] == "rules"
    assert len(data["scoring_sections"]) == 1
    assert any("LLM 辅助提取失败" in warning for warning in data["warnings"])


# ---------------------------------------------------------------------------
# B. 目录锚点并集 + 不完整保护
# ---------------------------------------------------------------------------


def test_outline_anchor_union_contents_priority_and_dedupe(project):
    from app.services import chapter_generation as cg_module

    db = SessionLocal()
    try:
        whitelist = cg_module.current_requirements(db, UUID(project))
    finally:
        db.close()
    structure = {
        "document": {"id": "doc"},
        "scheme_contents": [
            {"key": "content:1", "order": 1, "title": "工程概况", "source_page": 126},
            {
                "key": "content:2",
                "order": 2,
                "title": "勘察设计组织机构设置及岗位职责",
                "source_page": 126,
            },
            {"key": "content:3", "order": 3, "title": "质量保证措施", "source_page": 126},
        ],
        "scoring_sections": [
            {
                "key": "scoring:1",
                "order": 1,
                "rule_key": "org",
                "title": "勘察设计组织机构设置及岗位职责",
            },
            {
                "key": "scoring:2",
                "order": 2,
                "rule_key": "difficulty",
                "title": "勘察设计工作重点、难点分析",
            },
        ],
        "format_sections": [
            {
                "key": "format:6",
                "number": 6,
                "numeral": "六",
                "title": "拟投入的勘察设计人员",
            },
            {"key": "format:8", "number": 8, "numeral": "八", "title": "质量保证措施"},
        ],
    }
    normalized, _ = op._build_tender_outline(_project_obj(project), whitelist, structure)
    level1 = [item for item in normalized if item["level"] == 1]
    assert [item["title"] for item in level1] == [
        "工程概况",
        "勘察设计组织机构设置及岗位职责",
        "质量保证措施",
        "勘察设计工作重点、难点分析",
        "拟投入的勘察设计人员",
    ]
    assert level1[0]["source"] == "投标文件格式 方案内容清单 第1项"
    assert level1[3]["source"] == "评标办法 2.2.4(2) 第2项"
    assert level1[4]["source"] == "投标文件格式 第六项"
    # scoring:1 与 format:8 已被内容清单覆盖，不重复建章
    assert [item["title"] for item in level1].count("质量保证措施") == 1


def test_outline_structure_incomplete_returns_422(as_alice, project):
    _multi_page_block(project, {5: ONE_SCORING_TEXT})
    _req(project, "完成初步设计阶段勘察设计工作。", status="confirmed", category="service")
    resp = as_alice.post(f"/api/v1/projects/{project}/outline:generate", json={})
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == "STRUCTURE_INCOMPLETE"
    assert body["details"]["scoring_count"] == 1
    assert body["details"]["contents_count"] == 0
    assert body["details"]["suggestion"]
    assert as_alice.get(f"/api/v1/projects/{project}/chapters").json() == []


def test_regenerate_structure_incomplete_also_422(as_alice, project):
    _multi_page_block(project, {5: ONE_SCORING_TEXT})
    _req(project, "完成初步设计阶段勘察设计工作。", status="confirmed", category="service")
    resp = as_alice.post(
        f"/api/v1/projects/{project}/outline:regenerate", json={"instruction": "按清单组织"}
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "STRUCTURE_INCOMPLETE"


# ---------------------------------------------------------------------------
# C. 整目录按意见重新生成
# ---------------------------------------------------------------------------


def _seed_contents_project(project):
    _multi_page_block(project, {126: S2_CONTENTS_TEXT})
    _req(
        project,
        "勘察设计方案内容完整、符合规范要求，满足招标需要得 4 分。",
        category="scoring",
        score="4",
        status="confirmed",
    )
    _req(project, "投标人应明确项目负责人及岗位职责。", category="personnel", status="confirmed")
    _req(project, "勘察设计服务期限 30 日历天，应编制进度计划。", category="schedule", status="confirmed")


def test_regenerate_confirmed_409_then_unconfirm_then_success(
    as_alice, as_bob, project, install_stub
):
    _seed_contents_project(project)
    old_id = _make_chapter(
        project,
        [],
        title="旧目录第一章",
        order_no=1,
        section_key="scoring:1",
        source="评标办法 2.2.4(2) 第1项",
    )
    old_rev = _add_revision(old_id, "旧正文内容")

    # 先确认目录
    confirmed = as_alice.post(
        f"/api/v1/projects/{project}/outline:confirm", json={"chapter_ids": [old_id]}
    )
    assert confirmed.status_code == 200, confirmed.text

    blocked = as_alice.post(
        f"/api/v1/projects/{project}/outline:regenerate", json={"instruction": "按清单组织"}
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "OUTLINE_CONFIRMED"
    assert "unconfirm" in blocked.json()["details"]["suggestion"]

    # 非 owner 不能解除确认
    from tests.test_d8_chapters import _add_member
    from app.seed import USER_BOB

    _add_member(project, role="reviewer", user_id=USER_BOB)
    denied = as_bob.post(f"/api/v1/projects/{project}/outline:unconfirm")
    assert denied.status_code == 403

    unconfirmed = as_alice.post(f"/api/v1/projects/{project}/outline:unconfirm")
    assert unconfirmed.status_code == 200, unconfirmed.text
    assert unconfirmed.json()["unconfirmed"] == 1
    assert all(item["status"] == "draft" for item in unconfirmed.json()["chapters"])

    stub = install_stub(
        {
            "chapters": [
                {
                    "title": "工程概况与勘察设计范围",
                    "anchor_keys": ["content:1", "content:2"],
                },
                {"title": "勘察设计依据与工作目标", "anchor_keys": ["content:3"]},
                {"title": "勘察设计机构设置与岗位职责", "anchor_keys": ["content:4"]},
                {"title": "勘察设计说明和方案", "anchor_keys": ["content:5"]},
                {"title": "拟投入的勘察设计人员", "anchor_keys": ["content:6"]},
                {
                    "title": "质量、进度、保密保证措施",
                    "anchor_keys": ["content:7"],
                },
                {"title": "勘察设计安全保证措施", "anchor_keys": ["content:8"]},
                {
                    "title": "勘察设计工作重点、难点分析",
                    "anchor_keys": ["content:9"],
                },
                {
                    "title": "对本工程勘察设计的合理化建议",
                    "anchor_keys": ["content:10"],
                },
            ]
        }
    )
    resp = as_alice.post(
        f"/api/v1/projects/{project}/outline:regenerate",
        json={"instruction": "合并工程概况和勘察设计范围章节"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["mode"] == "tender_structure"
    assert data["archived_previous"] == 1
    assert data["revisions_marked_recheck"] == 1
    assert len(stub.calls) == 1
    prompt = stub.calls[0]["messages"][0]["content"]
    assert "合并工程概况和勘察设计范围章节" in prompt
    assert stub.calls[0]["thinking"] is False

    level1 = [c for c in data["chapters"] if c["level"] == 1]
    assert len(level1) == 9
    assert level1[0]["title"] == "工程概况与勘察设计范围"
    assert level1[0]["section_key"] == "content:1,content:2"

    # 旧章节归档、正文版本保留并标记需复核
    db = SessionLocal()
    try:
        old = db.query(Chapter).filter(Chapter.id == UUID(old_id)).first()
        assert old is not None and old.archived is True and old.order_no < 0
        revision = db.query(ChapterRevision).filter(ChapterRevision.id == UUID(old_rev)).first()
        assert revision is not None and revision.needs_recheck is True
    finally:
        db.close()
    kept = as_alice.get(f"/api/v1/chapter-revisions/{old_rev}")
    assert kept.status_code == 200
    assert kept.json()["blocks"][0]["text"] == "旧正文内容"
    audit = _audits("outline.regenerate")[-1]["detail"]
    assert audit["instruction"] == "合并工程概况和勘察设计范围章节"
    assert audit["instruction_provided"] is True
    assert audit["archived_previous"] == 1
    assert audit["structure_contents_total"] == 10
    assert _audits("outline.unconfirm")[-1]["detail"]["unconfirmed"] == 1


def test_regenerate_without_instruction_is_deterministic(as_alice, project, install_stub):
    _seed_contents_project(project)
    stub = install_stub([])  # 空 instruction 不应调用模型
    resp = as_alice.post(f"/api/v1/projects/{project}/outline:regenerate", json={})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert stub.calls == []
    assert data["usage"]["input_tokens"] == 0
    level1 = [c for c in data["chapters"] if c["level"] == 1]
    assert [c["title"] for c in level1] == S2_CONTENTS
    assert [c["section_key"] for c in level1] == [f"content:{i}" for i in range(1, 11)]
    assert data["instruction"] is None


def test_regenerate_instruction_llm_failure_keeps_structure(
    as_alice, project, install_stub
):
    _seed_contents_project(project)
    # _call_json 对网络错误重试 1 次，因此需要两个错误输出
    install_stub(
        LLMError("LLM_NETWORK_ERROR", "模型网关连接失败：ConnectError"),
        LLMError("LLM_NETWORK_ERROR", "模型网关连接失败：ConnectError"),
    )
    resp = as_alice.post(
        f"/api/v1/projects/{project}/outline:regenerate",
        json={"instruction": "合并质量和进度章节"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert [c["title"] for c in data["chapters"] if c["level"] == 1] == S2_CONTENTS
    assert any("按意见调整目录失败" in warning for warning in data["warnings"])
