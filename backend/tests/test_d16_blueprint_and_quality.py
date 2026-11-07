"""D16 验收测试：全篇蓝图 / 前情摘要 / 多主题覆盖 / 子大纲 / 文风 lint / 一致性终审。

LLM 一律 stub（monkeypatch），不访问真实网关；双库（SQLite/PostgreSQL bid_poc_test）可跑。
"""
import json
from uuid import UUID, uuid4

import pytest

from app.db import SessionLocal
from app.llm import LLMError, LLMResult
from app.models import (
    Chapter,
    ChapterRevision,
    DocumentBlueprint,
    RequirementRevision,
)
from app.seed import TENANT_DEMO, USER_ALICE
from app.services import blueprint as blueprint_service
from app.services import chapter_context
from app.services import chapter_generation as cg
from app.services import chapter_plan
from app.services import consistency as consistency_service
from app.services import skills as skill_service
from app.services import style_lint
from app.services import topic_coverage


class StubLLM:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def chat(self, system, messages, max_tokens=2048, thinking=False):
        self.calls.append(
            {"system": system, "messages": messages, "max_tokens": max_tokens, "thinking": thinking}
        )
        item = self.outputs.pop(0)
        if isinstance(item, Exception):
            raise item
        text = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        return LLMResult(
            text=text, thinking="", model="stub-model", input_tokens=10, output_tokens=20, raw={}
        )


@pytest.fixture()
def project(as_alice):
    response = as_alice.post(
        "/api/v1/projects",
        json={"name": "D16测试项目", "engineering_type": "river", "service_stage": "初步设计"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _chapter(
    pid,
    title,
    *,
    order_no=1,
    level=1,
    parent_id=None,
    objective="说明本章工作内容与保障措施。",
    requirement_ids=None,
    section_key=None,
):
    db = SessionLocal()
    try:
        row = Chapter(
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            parent_id=UUID(parent_id) if parent_id else None,
            title=title,
            level=level,
            order_no=order_no,
            objective=objective,
            requirement_revision_ids=requirement_ids or [],
            target_length=1800,
            status="draft",
            section_key=section_key,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return str(row.id)
    finally:
        db.close()


def _revision(chapter_id, blocks, *, revision=1, responses=None, issues=None):
    db = SessionLocal()
    try:
        row = ChapterRevision(
            tenant_id=TENANT_DEMO,
            chapter_id=UUID(chapter_id),
            revision=revision,
            content_json={
                "blocks": blocks,
                "claims": [],
                "requirement_responses": responses or [],
            },
            input_snapshot={},
            model="stub",
            prompt_version="test",
            status="draft",
            source_state="none",
            issues=issues or [],
            open_questions=[],
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return str(row.id)
    finally:
        db.close()


def _requirement(pid, quote="完成初步设计阶段勘察设计工作。", category="scoring"):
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
            mandatory=True,
            is_disqualifying=False,
            status="confirmed",
            source_ids=[],
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return str(row.id)
    finally:
        db.close()


_TERM_POOL = [
    "勘察设计",
    "测绘",
    "地质勘察",
    "设计方案",
    "校审",
    "进度控制",
    "质量控制",
    "保密管理",
    "成果交付",
    "项目负责人",
    "技术标准",
    "现场服务",
    "方案比选",
    "后续服务",
]


def _blueprint_payload(titles, *, style="全篇用第三人称、先结论后依据。", terms=12):
    terminology = [
        {
            "term": _TERM_POOL[index],
            "definition": f"{_TERM_POOL[index]}的统一含义",
            "usage": f"全篇统一用{_TERM_POOL[index]}",
        }
        for index in range(min(terms, len(_TERM_POOL)))
    ]
    return {
        "style_basis": style,
        "terminology": terminology,
        "chapters": [
            {
                "order": index,
                "title": title,
                "role": f"第{index}章负责{title}。",
                "key_points": ["要点甲", "要点乙", "要点丙"],
                "bridge_to_next": "下一章承接本章结论。",
            }
            for index, title in enumerate(titles, start=1)
        ],
        "global_caution": "口径统一，不重复前情。",
    }


def _chapter_output(text="拟按招标文件要求组织勘察设计工作，明确岗位职责与质量责任。", headings=None):
    blocks = []
    for index, heading in enumerate(headings or ["总体方案"], start=1):
        blocks.append({"id": f"h{index}", "type": "heading", "level": 2, "text": heading})
        blocks.append({"id": f"p{index}", "type": "paragraph", "text": text})
    return {
        "blocks": blocks,
        "claims": [],
        "open_questions": [],
        "requirement_responses": [],
    }


# ---------------------------------------------------------------------------
# A. 蓝图生成 / 校验 / 激活 / 消费
# ---------------------------------------------------------------------------


def test_blueprint_generate_covers_chapters_and_saves_draft(as_alice, project, monkeypatch):
    _chapter(project, "工程概况", order_no=1)
    _chapter(project, "勘察设计质量、进度、保密等保证措施", order_no=2)
    stub = StubLLM([_blueprint_payload(["工程概况", "勘察设计质量、进度、保密等保证措施"])])
    monkeypatch.setattr(blueprint_service, "AnthropicCompatClient", lambda *a, **k: stub)

    response = as_alice.post(f"/api/v1/projects/{project}/blueprint:generate", json={})
    assert response.status_code == 200, response.text
    data = response.json()
    blueprint = data["blueprint"]
    assert blueprint["version"] == 1 and blueprint["status"] == "draft"
    assert [item["title"] for item in blueprint["chapters"]] == [
        "工程概况",
        "勘察设计质量、进度、保密等保证措施",
    ]
    assert len(blueprint["terminology"]) == 12
    assert stub.calls[0]["thinking"] is False
    assert stub.calls[0]["max_tokens"] == blueprint_service.BLUEPRINT_MAX_TOKENS

    active = as_alice.get(f"/api/v1/projects/{project}/blueprint").json()
    assert active["active"] is False and active["blueprint"] is None
    assert active["latest"]["version"] == 1


def test_blueprint_number_whitelist_drops_unknown_numbers(as_alice, project, monkeypatch):
    _chapter(project, "工程概况", order_no=1)
    payload = _blueprint_payload(["工程概况"], terms=10)
    payload["style_basis"] = "全篇用第三人称。治理河长 999.99km 属于编造。先结论后依据。"
    payload["chapters"][0]["key_points"] = ["说明治理河长 21.50km 的现状", "编造一个 888 天工期"]
    stub = StubLLM([payload])
    monkeypatch.setattr(blueprint_service, "AnthropicCompatClient", lambda *a, **k: stub)
    response = as_alice.post(f"/api/v1/projects/{project}/blueprint:generate", json={})
    assert response.status_code == 200, response.text
    blueprint = response.json()["blueprint"]
    assert "999.99" not in blueprint["style_basis"]
    assert "888" not in json.dumps(blueprint["chapters"], ensure_ascii=False)
    assert any("白名单外数值" in warning for warning in response.json()["warnings"])


def test_blueprint_activate_only_one_active_and_permissions(as_alice, as_bob, project):
    _chapter(project, "工程概况", order_no=1)
    db = SessionLocal()
    try:
        for version in (1, 2):
            db.add(
                DocumentBlueprint(
                    tenant_id=TENANT_DEMO,
                    project_id=UUID(project),
                    version=version,
                    blueprint_json=_blueprint_payload(["工程概况"]),
                    status="draft",
                    model="stub",
                    created_by=USER_ALICE,
                )
            )
        db.commit()
    finally:
        db.close()

    denied = as_bob.post(f"/api/v1/projects/{project}/blueprint:activate", json={})
    assert denied.status_code == 403
    first = as_alice.post(f"/api/v1/projects/{project}/blueprint:activate", json={})
    assert first.status_code == 200, first.text
    assert first.json()["blueprint"]["version"] == 2
    second = as_alice.post(
        f"/api/v1/projects/{project}/blueprint:activate",
        json={"blueprint_id": first.json()["blueprint"]["id"]},
    )
    assert second.status_code == 200
    db = SessionLocal()
    try:
        actives = (
            db.query(DocumentBlueprint)
            .filter(DocumentBlueprint.project_id == UUID(project), DocumentBlueprint.status == "active")
            .all()
        )
        assert len(actives) == 1
    finally:
        db.close()


def test_blueprint_edit_keeps_same_version_and_sanitizes(as_alice, project):
    _chapter(project, "工程概况", order_no=1)
    db = SessionLocal()
    try:
        row = DocumentBlueprint(
            tenant_id=TENANT_DEMO,
            project_id=UUID(project),
            version=1,
            blueprint_json=_blueprint_payload(["工程概况"]),
            status="draft",
            model="stub",
            created_by=USER_ALICE,
        )
        db.add(row)
        db.commit()
        blueprint_id = str(row.id)
    finally:
        db.close()
    response = as_alice.patch(
        f"/api/v1/blueprints/{blueprint_id}",
        json={"style_basis": "改为第一人称。出现 777 属于编造。", "terminology": [
            {"term": "勘察设计", "definition": "勘察与设计", "usage": "统一用勘察设计"}
        ]},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["blueprint"]["version"] == 1
    assert "777" not in data["blueprint"]["style_basis"]
    assert len(data["blueprint"]["terminology"]) == 1
    assert any("白名单外数值" in warning for warning in data["warnings"])


def test_chapter_generation_consumes_active_blueprint(as_alice, project, monkeypatch):
    req = _requirement(project)
    chapter_id = _chapter(
        project, "工程概况", order_no=1, requirement_ids=[req]
    )
    db = SessionLocal()
    try:
        db.add(
            DocumentBlueprint(
                tenant_id=TENANT_DEMO,
                project_id=UUID(project),
                version=3,
                blueprint_json={
                    **_blueprint_payload(["工程概况"], style="统一使用第三人称、先结论后依据。"),
                    "terminology": [
                        {"term": "勘察设计", "definition": "勘察与设计", "usage": "全篇统一用勘察设计"}
                    ],
                },
                status="active",
                model="stub",
                created_by=USER_ALICE,
            )
        )
        db.commit()
    finally:
        db.close()
    stub = StubLLM([_chapter_output()])
    monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: stub)
    response = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate", json={})
    assert response.status_code == 200, response.text
    payload = stub.calls[0]["system"] + "\n" + stub.calls[0]["messages"][0]["content"]
    assert "统一使用第三人称" in payload
    assert "本章在全篇中的分工" in payload
    assert "勘察设计：全篇统一用勘察设计" in payload
    snapshot = response.json()["revision"]["input_snapshot"]
    assert snapshot["blueprint_version"] == 3


def test_chapter_generation_without_blueprint_falls_back_with_warning(as_alice, project, monkeypatch):
    req = _requirement(project)
    chapter_id = _chapter(project, "工程概况", order_no=1, requirement_ids=[req])
    stub = StubLLM([_chapter_output()])
    monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: stub)
    response = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate", json={})
    assert response.status_code == 200, response.text
    assert any("未生成全篇蓝图" in warning for warning in response.json()["warnings"])
    assert response.json()["revision"]["input_snapshot"]["blueprint_version"] is None


# ---------------------------------------------------------------------------
# B. 前情摘要
# ---------------------------------------------------------------------------


def test_prior_context_uses_headings_summary_and_no_body_numbers(as_alice, project):
    first = _chapter(project, "工程概况", order_no=1, objective="工期30天，治理河长21.50km。")
    _revision(
        first,
        [
            {"id": "h1", "type": "heading", "level": 2, "text": "测绘工作方案"},
            {"id": "p1", "type": "paragraph", "text": "治理河长21.50km，服务期30日历天。"},
        ],
        responses=[{"requirement_id": str(uuid4()), "coverage": "addressed", "note": "已响应"}],
    )
    current = _chapter(project, "勘察设计方案", order_no=2)
    db = SessionLocal()
    try:
        context = chapter_context.build_prior_context(
            db, db.query(cg.Project).filter(cg.Project.id == UUID(project)).first(),
            db.query(Chapter).filter(Chapter.id == UUID(current)).first(),
            blueprint_json={
                "terminology": [
                    {"term": "勘察设计", "definition": "勘察与设计", "usage": "统一用勘察设计"}
                ]
            },
        )
    finally:
        db.close()
    assert "工程概况" in context["text"]
    assert "测绘工作方案" in context["text"]
    assert "21.50" not in context["text"] and "30" not in context["text"]
    assert "勘察设计：勘察与设计" in context["text"]
    assert context["terminology_count"] == 1


def test_generate_all_refreshes_prior_context_after_each_chapter(as_alice, project, monkeypatch):
    req = _requirement(project)
    first = _chapter(project, "工程概况", order_no=1, requirement_ids=[req])
    second = _chapter(project, "勘察设计方案", order_no=2, requirement_ids=[req])
    stub = StubLLM(
        [
            _chapter_output(headings=["工程概况小节"], text="第一段实质内容，不含数值。"),
            _chapter_output(headings=["设计方案小节"], text="第二段实质内容，不含数值。"),
        ]
    )
    monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: stub)
    response = as_alice.post(f"/api/v1/projects/{project}/chapters:generate-all", json={})
    assert response.status_code == 200, response.text
    assert response.json()["succeeded"] == 2
    second_prompt = stub.calls[1]["messages"][0]["content"]
    assert "前情摘要" in second_prompt
    assert "工程概况小节" in second_prompt
    assert "第一段实质内容" not in second_prompt  # 只给标题树/要点，不给正文


def test_prior_context_truncates_earliest_chapters(as_alice, project):
    for order in range(1, 6):
        chapter_id = _chapter(
            project,
            f"前序章节{order}",
            order_no=order,
            objective="说明本章的工作范围、技术路线、组织安排与保障措施，内容覆盖资料复核、现场踏勘、方案比选和成果审查。",
        )
        _revision(
            chapter_id,
            [{"id": "p1", "type": "paragraph", "text": "正文内容"}],
        )
    current = _chapter(project, "当前章节", order_no=6)
    db = SessionLocal()
    try:
        context = chapter_context.build_prior_context(
            db,
            db.query(cg.Project).filter(cg.Project.id == UUID(project)).first(),
            db.query(Chapter).filter(Chapter.id == UUID(current)).first(),
            max_chars=260,
        )
    finally:
        db.close()
    assert len(context["text"]) <= 260
    assert context["truncated"] is True
    assert "前序章节1" not in context["text"]


# ---------------------------------------------------------------------------
# C. 多主题覆盖 + 子大纲
# ---------------------------------------------------------------------------


def test_topic_expansion_three_two_and_single():
    assert topic_coverage.expand_topics("勘察设计质量、进度、保密等保证措施") == [
        "勘察设计质量",
        "进度",
        "保密",
    ]
    assert topic_coverage.expand_topics("勘察设计范围、勘察设计内容") == [
        "勘察设计范围",
        "勘察设计内容",
    ]
    assert topic_coverage.expand_topics("勘察设计安全保证措施") == ["勘察设计安全保证措施"]
    # “与”不切分，避免误伤
    assert topic_coverage.expand_topics("项目理解与技术路线") == ["项目理解与技术路线"]


def test_topic_coverage_check_and_prompt_requirement():
    coverage = topic_coverage.check_coverage(
        [{"id": "h1", "type": "heading", "level": 2, "text": "进度保证措施"}],
        "勘察设计质量、进度、保密等保证措施",
    )
    assert coverage["multi"] is True
    assert set(coverage["missing"]) == {"勘察设计质量", "保密"}
    requirement = topic_coverage.topic_prompt_requirements("勘察设计质量、进度、保密等保证措施")
    assert "每个主题都必须至少有一个二级小节" in requirement
    assert topic_coverage.topic_prompt_requirements("工程概况") is None


def test_topic_missing_triggers_one_regeneration_and_resolves(as_alice, project, monkeypatch):
    req = _requirement(project)
    chapter_id = _chapter(
        project,
        "勘察设计质量、进度、保密等保证措施",
        order_no=1,
        requirement_ids=[req],
    )
    first = _chapter_output(headings=["进度安排"])
    second = _chapter_output(headings=["勘察设计质量保证措施", "进度保证措施", "保密保证措施"])
    stub = StubLLM([first, second])
    monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: stub)
    response = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate", json={})
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(stub.calls) == 2
    assert any("自动重生成一次" in warning for warning in data["warnings"])
    assert data["revision"]["input_snapshot"]["topic_regenerated"] is True
    assert "TOPIC_NOT_COVERED" not in {issue["code"] for issue in data["issues"]}
    assert data["revision"]["input_snapshot"]["topic_coverage"]["missing"] == []


def test_topic_missing_after_regeneration_keeps_blocker_issue(as_alice, project, monkeypatch):
    req = _requirement(project)
    chapter_id = _chapter(
        project,
        "勘察设计质量、进度、保密等保证措施",
        order_no=1,
        requirement_ids=[req],
    )
    stub = StubLLM([_chapter_output(headings=["进度安排"]), _chapter_output(headings=["进度安排"])])
    monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: stub)
    response = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate", json={})
    assert response.status_code == 200, response.text
    issues = {issue["code"]: issue for issue in response.json()["issues"]}
    assert "TOPIC_NOT_COVERED" in issues
    assert issues["TOPIC_NOT_COVERED"]["severity"] == "blocker"
    assert len(stub.calls) == 2


def test_sub_outline_scheme_has_entities_and_avoids_other_titles(as_alice, project):
    _chapter(project, "工程概况", order_no=1)
    chapter_id = _chapter(project, "勘察设计说明和勘察设计方案", order_no=2)
    db = SessionLocal()
    try:
        chapter = db.query(Chapter).filter(Chapter.id == UUID(chapter_id)).first()
        plan = chapter_plan.build_sub_outline(
            db,
            db.query(cg.Project).filter(cg.Project.id == UUID(project)).first(),
            chapter,
            blueprint_json=None,
            skill=skill_service.load_skill("water_design_v1"),
            use_llm=False,
        )
    finally:
        db.close()
    titles = [section["title"] for section in plan["sections"]]
    assert 3 <= len(titles) <= 7
    assert any("测绘" in title for title in titles)
    assert any("勘察工作" in title for title in titles)
    assert any("设计方案" in title for title in titles)
    assert any("设备" in title for title in titles)
    assert "工程概况" not in titles
    assert plan["usage"]["input_tokens"] == 0  # use_llm=False 不产生额外消耗


def test_sub_outline_avoids_same_title_as_other_level1(as_alice, project):
    _chapter(project, "质量目标", order_no=1)
    chapter_id = _chapter(project, "质量保证措施", order_no=2)
    db = SessionLocal()
    try:
        chapter = db.query(Chapter).filter(Chapter.id == UUID(chapter_id)).first()
        plan = chapter_plan.build_sub_outline(
            db,
            db.query(cg.Project).filter(cg.Project.id == UUID(project)).first(),
            chapter,
            skill=skill_service.load_skill("water_design_v1"),
            use_llm=False,
        )
    finally:
        db.close()
    titles = [section["title"] for section in plan["sections"]]
    assert "质量目标" not in titles
    assert any(title.startswith("质量目标") for title in titles)


def test_sub_outline_includes_every_topic(as_alice, project):
    chapter_id = _chapter(project, "勘察设计质量、进度、保密等保证措施", order_no=1)
    db = SessionLocal()
    try:
        chapter = db.query(Chapter).filter(Chapter.id == UUID(chapter_id)).first()
        plan = chapter_plan.build_sub_outline(
            db,
            db.query(cg.Project).filter(cg.Project.id == UUID(project)).first(),
            chapter,
            skill=skill_service.load_skill("water_design_v1"),
            use_llm=False,
        )
    finally:
        db.close()
    titles = [section["title"] for section in plan["sections"]]
    for topic in ("勘察设计质量", "进度", "保密"):
        assert any(topic in title for title in titles), (topic, titles)
    assert 3 <= len(titles) <= 7


def test_generation_uses_sub_outline_skeleton(as_alice, project, monkeypatch):
    req = _requirement(project)
    chapter_id = _chapter(
        project, "勘察设计说明和勘察设计方案", order_no=1, requirement_ids=[req]
    )
    stub = StubLLM([_chapter_output(headings=["测绘工作方案"])])
    monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: stub)
    response = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate", json={})
    assert response.status_code == 200, response.text
    prompt = stub.calls[0]["messages"][0]["content"]
    assert "本章子大纲" in prompt
    assert "测绘工作方案" in prompt
    sub_outline = response.json()["revision"]["sub_outline"]
    assert sub_outline and sub_outline["sections"]


def test_generation_moves_placeholders_out_of_body(as_alice, project, monkeypatch):
    req = _requirement(project)
    chapter_id = _chapter(project, "拟投入的勘察设计人员", order_no=1, requirement_ids=[req])
    output = {
        "blocks": [
            {"id": "p1", "type": "paragraph", "text": "拟投入人员12人，分3个专业组开展工作。"}
        ],
        "claims": [
            {
                "id": "c1",
                "block_id": "p1",
                "quote": "拟投入人员12人，分3个专业组开展工作。",
                "claim_type": "proposed_method",
                "source_ids": [],
                "fact_refs": [],
            }
        ],
        "open_questions": [],
        "requirement_responses": [],
    }
    stub = StubLLM([output])
    monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: stub)
    response = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate", json={})
    assert response.status_code == 200, response.text
    # D33/B2：清洗后无正文可保留且无旧稿 → 块被移除，占位/待核实均不进入正文。
    assert response.json()["revision"]["blocks"] == []
    assert "【待核实】" not in json.dumps(response.json()["revision"]["blocks"], ensure_ascii=False)
    assert cg.REGEN_REQUIRED_TEXT not in json.dumps(response.json()["revision"]["blocks"], ensure_ascii=False)
    assert any(i['code'] == 'EVIDENCE_REGEN_REQUIRED' and i['status'] == 'found' for i in response.json()['issues'])
    assert any(i["code"] == "GENERATION_FAILED_BLOCK_REMOVED" for i in response.json()["issues"])
    assert any(q.get("category") == "generation_failed" for q in response.json()["open_questions"])
    assert any("12" in question["question"] for question in response.json()["open_questions"])


# ---------------------------------------------------------------------------
# D. 文风 lint
# ---------------------------------------------------------------------------


def test_style_lint_four_rules_positive_and_negative():
    issues = style_lint.lint_blocks(
        [
            {
                "id": "p1",
                "type": "paragraph",
                "text": "本章将介绍工作内容。工程名称：某河治理；编号：A-01；地址：某县。"
                "不替代正式设计文件。",
            },
            {"id": "p2", "type": "paragraph", "text": "该段需要补充【待核实】。"},
            {"id": "p3", "type": "paragraph", "text": "长" * 170},
            {
                "id": "p4",
                "type": "paragraph",
                "text": "拟按招标文件要求组织测绘、勘察与设计工作，项目负责人对成果质量负责。",
            },
        ]
    )
    codes = [issue["code"] for issue in issues]
    for code in (
        "STYLE_META_NARRATIVE",
        "STYLE_PLACEHOLDER_IN_TEXT",
        "STYLE_LIST_DUMP",
        "STYLE_LONG_SENTENCE",
    ):
        assert code in codes
    assert all(issue["severity"] == "minor" for issue in issues)
    negative = style_lint.lint_blocks(
        [
            {
                "id": "p1",
                "type": "paragraph",
                "text": "拟按招标文件要求组织测绘、勘察与设计工作，项目负责人对成果质量负责。",
            }
        ]
    )
    assert negative == []


def test_skill_1_1_0_loads_style_rules_and_scheme_entities():
    skill = skill_service.load_skill("water_design_v1")
    assert skill_service.parse_version(skill["version"]) >= (1, 1, 0)
    assert "文风规则（v1.1.0）" in skill["system"]
    for entry in skill["chapter_list"]:
        # 通用文风由每次请求的 system 注入；章节卡可更新，不要求复制旧版本标题。
        assert entry["content"].strip()
    assert "正面段落范式" in skill["chapters"]["overview"]["content"]
    assert "测绘工作方案" in skill["chapters"]["scheme"]["content"]


# ---------------------------------------------------------------------------
# E. 一致性终审
# ---------------------------------------------------------------------------


def test_all_consumers_pick_max_revision_not_created_at(as_alice, project):
    """D16 口径：前情/终审/导出/列表一律取 revision 号最大的版本，不是 created_at 最新。"""
    from datetime import datetime, timedelta

    from app.services import docx_export

    first = _chapter(project, "工程概况", order_no=1)
    second = _chapter(project, "设计方案", order_no=2)
    old_text = "旧版本内容只用于对照，不应被任何消费路径读取。"
    new_text = (
        "本项目拟先复核基础资料，再开展现场踏勘与方案比选，"
        "所有成果均经专业校核、项目审核和技术负责人批准后提交。"
    )
    first_v1 = _revision(first, [{"id": "p1", "type": "paragraph", "text": old_text}], revision=1)
    first_v2 = _revision(first, [{"id": "p1", "type": "paragraph", "text": new_text}], revision=2)
    second_v2 = _revision(second, [{"id": "p1", "type": "paragraph", "text": new_text}], revision=2)
    # 人为把 v1 的 created_at 改到未来：按 created_at 排序会误取 v1
    db = SessionLocal()
    try:
        future = datetime.utcnow() + timedelta(days=10)
        row = db.query(ChapterRevision).filter(ChapterRevision.id == UUID(first_v1)).first()
        row.created_at = future
        db.commit()
        latest_map = docx_export.latest_revisions(db, [UUID(first)])
        assert str(latest_map[UUID(first)].id) == first_v2
        assert str(latest_map[UUID(first)].id) != first_v1
        cg_latest = cg._latest_revisions(db, [UUID(first)])
        assert str(cg_latest[UUID(first)].id) == first_v2
        chapter = db.query(Chapter).filter(Chapter.id == UUID(first)).first()
        project_row = db.query(cg.Project).filter(cg.Project.id == UUID(project)).first()
        context = chapter_context.build_prior_context(db, project_row, chapter)
        assert context["chapters"] == []  # 第一章没有前情
        second_chapter = db.query(Chapter).filter(Chapter.id == UUID(second)).first()
        context2 = chapter_context.build_prior_context(db, project_row, second_chapter)
        assert context2["chapters"][0]["has_revision"] is True
    finally:
        db.close()

    # P05 版本下拉与默认展示也按 revision 号倒序（首项=最新）
    revisions = as_alice.get(f"/api/v1/chapters/{first}/revisions").json()
    assert [item["revision"] for item in revisions] == [2, 1]

    # 终审重复检测读取的是 v2 文本（两条 v2 完全相同 → 应报重复）
    response = as_alice.post(f"/api/v1/projects/{project}/consistency:review", json={})
    assert response.status_code == 200, response.text
    duplicates = [
        issue for issue in response.json()["issues"] if issue["code"] == "CROSS_CHAPTER_DUPLICATION"
    ]
    assert duplicates
    assert "旧版本" not in json.dumps(duplicates, ensure_ascii=False)


def test_consistency_detects_cross_chapter_duplication(as_alice, project):
    first = _chapter(project, "工程概况", order_no=1)
    second = _chapter(project, "设计方案", order_no=2)
    duplicate = (
        "本项目拟先复核基础资料，再开展现场踏勘与方案比选，"
        "所有成果均经专业校核、项目审核和技术负责人批准后提交。"
    )
    _revision(first, [{"id": "p1", "type": "paragraph", "text": duplicate}])
    _revision(second, [{"id": "p2", "type": "paragraph", "text": duplicate}])
    response = as_alice.post(f"/api/v1/projects/{project}/consistency:review", json={})
    assert response.status_code == 200, response.text
    data = response.json()
    issues = [issue for issue in data["issues"] if issue["code"] == "CROSS_CHAPTER_DUPLICATION"]
    assert issues
    detail = issues[0]["detail"]
    assert detail["left"]["order_no"] == 1 and detail["right"]["order_no"] == 2
    assert data["summary"]["duplicate_pairs"] >= 1


def test_consistency_detects_terminology_variant(as_alice, project):
    first = _chapter(project, "工程概况", order_no=1)
    second = _chapter(project, "设计方案", order_no=2)
    _revision(first, [{"id": "p1", "type": "paragraph", "text": "勘察设计工作按合同约定开展。"}])
    _revision(second, [{"id": "p2", "type": "paragraph", "text": "勘测设计成果按规定提交。"}])
    db = SessionLocal()
    try:
        db.add(
            DocumentBlueprint(
                tenant_id=TENANT_DEMO,
                project_id=UUID(project),
                version=1,
                blueprint_json={
                    "style_basis": "统一文风。",
                    "terminology": [
                        {
                            "term": "勘察设计",
                            "definition": "勘察与设计",
                            "usage": "全篇统一用“勘察设计”，不写“勘测设计”",
                        }
                    ],
                    "chapters": [],
                    "global_caution": "",
                },
                status="active",
                model="stub",
                created_by=USER_ALICE,
            )
        )
        db.commit()
    finally:
        db.close()
    response = as_alice.post(f"/api/v1/projects/{project}/consistency:review", json={})
    assert response.status_code == 200, response.text
    issues = [issue for issue in response.json()["issues"] if issue["code"] == "TERM_INCONSISTENT"]
    assert issues
    assert issues[0]["detail"]["variant"] == "勘测设计"


def test_consistency_aggregates_topic_gaps_and_persists_report(as_alice, project):
    chapter_id = _chapter(project, "勘察设计质量、进度、保密等保证措施", order_no=1)
    _revision(
        chapter_id,
        [
            {"id": "h1", "type": "heading", "level": 2, "text": "进度保证措施"},
            {"id": "p1", "type": "paragraph", "text": "进度按合同约定执行。"},
        ],
    )
    response = as_alice.post(f"/api/v1/projects/{project}/consistency:review", json={"use_llm": False})
    assert response.status_code == 200, response.text
    data = response.json()
    topic_issues = [issue for issue in data["issues"] if issue["code"] == "TOPIC_NOT_COVERED"]
    assert topic_issues and topic_issues[0]["detail"]["order_no"] == 1
    assert data["summary"]["chapters_checked"] >= 1
    assert data["summary"]["by_code"]["TOPIC_NOT_COVERED"] >= 1

    latest = as_alice.get(f"/api/v1/projects/{project}/consistency").json()
    assert latest["has_report"] is True
    assert latest["report"]["id"] == data["id"]


def test_consistency_optional_llm_suggestions(as_alice, project, monkeypatch):
    chapter_id = _chapter(project, "工程概况", order_no=1)
    _revision(chapter_id, [{"id": "p1", "type": "paragraph", "text": "工程概况按合同约定说明。"}])
    stub = StubLLM(
        [
            {
                "suggestions": [
                    {"order": 1, "type": "衔接", "suggestion": "补充与设计方案的衔接。", "reason": "跨章呼应"}
                ]
            }
        ]
    )
    monkeypatch.setattr(consistency_service, "AnthropicCompatClient", lambda *a, **k: stub)
    response = as_alice.post(f"/api/v1/projects/{project}/consistency:review", json={"use_llm": True})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["use_llm"] is True
    assert any(issue["code"] == "CONSISTENCY_LLM_SUGGESTION" for issue in data["issues"])
    assert data["usage"]["input_tokens"] == 10


def test_consistency_llm_failure_keeps_rule_results(as_alice, project, monkeypatch):
    chapter_id = _chapter(project, "工程概况", order_no=1)
    _revision(chapter_id, [{"id": "p1", "type": "paragraph", "text": "工程概况按合同约定说明。"}])
    stub = StubLLM([LLMError("LLM_NETWORK_ERROR", "模型网关连接失败：ConnectError")])
    monkeypatch.setattr(consistency_service, "AnthropicCompatClient", lambda *a, **k: stub)
    response = as_alice.post(f"/api/v1/projects/{project}/consistency:review", json={"use_llm": True})
    assert response.status_code == 200, response.text
    data = response.json()
    assert any("LLM 复核失败" in warning for warning in data["warnings"])
    assert data["summary"]["chapters_checked"] >= 1
