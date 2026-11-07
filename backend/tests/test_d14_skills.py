"""D14 验收：water_design_v1 加载/匹配/注入、反馈写入、候选脱敏、审批版本与回滚。

所有 LLM 调用均为 stub；skill 文件在临时目录里操作，不污染仓库内的真实专业包。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import yaml
from sqlalchemy import inspect

from app.db import SessionLocal
from app.llm import LLMResult
from app.models import (
    Document,
    DocumentVersion,
    FeedbackEvent,
    ParseRun,
    RequirementRevision,
    SkillCandidate,
    SkillVersion,
    SourceBlock,
)
from app.seed import TENANT_DEMO
from app.services import chapter_generation as cg
from app.services import chapter_revision_ops
from app.services import reextract
from app.services import skill_learning
from app.services import skills


# ---------------------------------------------------------------------------
# 测试辅助
# ---------------------------------------------------------------------------


class StubLLM:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def chat(self, system, messages, max_tokens=2048, thinking=False):
        self.calls.append({"system": system, "messages": messages, "thinking": thinking})
        item = self.outputs.pop(0)
        if isinstance(item, Exception):
            raise item
        text = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        return LLMResult(
            text=text,
            thinking="",
            model="stub-model",
            input_tokens=10,
            output_tokens=20,
            raw={},
        )


@pytest.fixture()
def skill_env(tmp_path, monkeypatch):
    """隔离复制当前专业包；仅将测试版本号重置为1.0.0，内容保持当前卡片集。"""
    source = Path(skills.SKILLS_DIR) / "water_design_v1"
    root = tmp_path / "skills"
    target = root / "water_design_v1"
    shutil.copytree(source, target)
    shutil.rmtree(target / "versions", ignore_errors=True)
    learned_rule = target / "rules" / "learned_rules.yaml"
    if learned_rule.exists():
        learned_rule.unlink()
    learned_dir = target / "learned"
    if learned_dir.exists():
        shutil.rmtree(learned_dir)
    manifest_path = target / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["version"] = "1.0.0"
    manifest_path.write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False, width=100),
        encoding="utf-8",
    )
    monkeypatch.setattr(skills, "SKILLS_DIR", root)

    # 双库测试可能复用同一个测试库：清掉本 skill 的历史版本/候选，保证每个用例独立
    db = SessionLocal()
    try:
        if inspect(db.get_bind()).has_table("skill_versions"):
            db.query(SkillCandidate).filter(
                SkillCandidate.skill_name == "water_design_v1"
            ).delete(synchronize_session=False)
            db.query(SkillVersion).filter(
                SkillVersion.skill_name == "water_design_v1"
            ).delete(synchronize_session=False)
            db.commit()
    except Exception:  # noqa: BLE001 - 表尚未由 lifespan 创建时跳过
        db.rollback()
    finally:
        db.close()
    return skills.load_skill("water_design_v1")


@pytest.fixture()
def project(as_alice):
    r = as_alice.post(
        "/api/v1/projects",
        json={"name": "D14测试项目", "engineering_type": "river", "service_stage": "初步设计"},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _req(db, pid, *, quote="投标人应提交勘察设计方案并说明技术路线。", status="candidate", source_ids=None):
    row = RequirementRevision(
        logical_id=uuid4(),
        revision=1,
        tenant_id=TENANT_DEMO,
        project_id=UUID(pid),
        scope_type="project_common",
        category="scoring",
        quote=quote,
        mandatory=True,
        is_disqualifying=False,
        score="10",
        source_ids=source_ids or [],
        status=status,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return str(row.id)


def _fact(db, pid, *, key="service_duration", value="30", status="candidate"):
    from app.models import FactRevision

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
        unit="日历天",
        conditions={},
        claim_type="source_fact",
        source_ids=[],
        status=status,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return str(row.id)


def _block(db, pid, text="投标人应提交勘察设计方案并说明技术路线。", page=1):
    doc = Document(
        tenant_id=TENANT_DEMO,
        project_id=UUID(pid),
        role="tender",
        title="D14测试招标文件.pdf",
        classification="local_only",
    )
    db.add(doc)
    db.flush()
    ver = DocumentVersion(
        tenant_id=TENANT_DEMO,
        document_id=doc.id,
        revision=1,
        original_filename="t.pdf",
        object_key=f"test/{uuid4()}.pdf",
        sha256="b" * 64,
        size_bytes=100,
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
    )
    db.add(run)
    db.flush()
    block = SourceBlock(
        tenant_id=TENANT_DEMO,
        parse_run_id=run.id,
        document_version_id=ver.id,
        page_no=page,
        block_type="page",
        text=text,
        content_sha256="c" * 64,
        extraction_quality="textlayer",
    )
    db.add(block)
    db.commit()
    db.refresh(block)
    return str(block.id)


def _chapter_output(req_id: str, text: str = "本章将按招标要求组织勘察设计工作，明确岗位职责与质量责任。"):
    return {
        "blocks": [
            {"id": "b1", "type": "heading", "level": 2, "text": "总体方案"},
            {"id": "b2", "type": "paragraph", "text": text},
        ],
        "claims": [],
        "open_questions": [],
        "requirement_responses": [
            {"requirement_id": req_id, "block_ids": ["b2"], "coverage": "partial", "note": "已响应"}
        ],
    }


def _create_chapter(as_alice, pid, req_id, title="勘察设计方案"):
    r = as_alice.post(
        f"/api/v1/projects/{pid}/chapters",
        json={
            "title": title,
            "objective": "说明勘察设计技术路线与工作内容。",
            "target_length": 1800,
            "requirement_revision_ids": [req_id],
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _feedback(db, pid, *, instruction, object_type="outline", action="rewrite"):
    row = FeedbackEvent(
        tenant_id=TENANT_DEMO,
        project_id=UUID(pid),
        object_type=object_type,
        object_id=None,
        action=action,
        instruction=instruction,
        before_json={"status": "candidate"},
        after_json={"status": "rejected"},
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return str(row.id)


def _candidate_payload(feedback_ids, *, title="补充地质条件分析", content="勘察类章节应补充地质条件分析并说明资料缺口。", rationale="来自用户反馈的通用要求"):
    return {
        "candidates": [
            {
                "type": "prompt",
                "title": title,
                "content": content,
                "rationale": rationale,
                "source_feedback_ids": feedback_ids,
            }
        ]
    }


# ---------------------------------------------------------------------------
# A. skill 加载 / 章节匹配 / 提示词注入
# ---------------------------------------------------------------------------


def test_skill_load_and_chapter_matching(skill_env):
    skill = skills.load_skill("water_design_v1")
    assert skill["version"] == "1.0.0"
    assert skills.active_version("water_design_v1") == "1.0.0"
    assert len(skill["chapter_list"]) == len(skill_env['manifest']['chapters'])
    assert len(skill["rules"]) >= 5
    assert "MIT" in skill["sources"] and "Apache-2.0" in skill["sources"]
    assert "未复制" in skill["sources"]

    expected = {
        "工程概况": "overview",
        "勘察设计组织机构设置及岗位职责": "org",
        "勘察设计方案": "scheme",
        "质量保证措施": "quality",
        "进度保证措施": "schedule",
        "勘察设计工作重点、难点分析": "difficulty",
        "拟投入的勘察设计人员": "personnel",
        "勘察设计质量、进度、保密等保证措施": "measures",
        "保密保证措施": "secrecy",
        "对本工程勘察设计的合理化建议": "suggestions",
        "后续服务人员安排": "followup",
    }
    if any(c['key'] == 'safety' for c in skill_env['manifest']['chapters']):
        expected['勘察设计安全保证措施'] = 'safety'
    assert set(skill["chapters"]) == set(expected.values())
    for title, key in expected.items():
        guidance = skills.select_chapter_guidance(title, skill=skill)
        assert guidance is not None, title
        assert guidance["key"] == key, title
    assert skills.select_chapter_guidance("其他无关章节", skill=skill) is None

    fragment = skills.build_prompt_fragment(skill, "勘察设计方案", section_key="scoring:2")
    assert "water_design_v1 v1.0.0" in fragment
    assert "本章专业指引：勘察设计方案" in fragment
    assert "SKILL_NUMERIC_TERM_UNSUPPORTED" in fragment


def test_chapter_generation_injects_skill_and_records_version(
    as_alice, project, skill_env, monkeypatch
):
    db = SessionLocal()
    try:
        req_id = _req(db, project)
    finally:
        db.close()
    chapter_id = _create_chapter(as_alice, project, req_id)
    stub = StubLLM([_chapter_output(req_id)])
    monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: stub)

    r = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate", json={})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["skill_versions"] == {"water_design_v1": "1.0.0"}
    assert data["skill_name"] == "water_design_v1"
    assert data["revision"]["input_snapshot"]["skill_versions"] == {
        "water_design_v1": "1.0.0"
    }
    # D16/D17：生成提示词版本随蓝图/前情/子大纲/冲突与范围约束升级为 d17-v1
    assert data["revision"]["prompt_version"] == "d17-v1"
    system = stub.calls[0]["system"]
    assert "water_design_v1 v1.0.0" in system
    assert "本章专业指引：勘察设计方案" in system
    assert "禁止编造" in system


def test_skills_api_list_and_detail(as_alice, skill_env):
    r = as_alice.get("/api/v1/skills")
    assert r.status_code == 200, r.text
    items = {item["name"]: item for item in r.json()}
    assert "water_design_v1" in items
    assert items["water_design_v1"]["version"] == "1.0.0"
    assert items["water_design_v1"]["chapter_count"] == len(skill_env['manifest']['chapters'])

    r = as_alice.get("/api/v1/skills/water_design_v1")
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["scope"].startswith("水利勘察设计")
    assert len(detail["chapters"]) == len(skill_env['manifest']['chapters'])
    assert {c["key"] for c in detail["chapters"]} == set(skill_env["chapters"])
    assert detail["versions"]
    assert detail["versions"][0]["status"] == "active"


def test_no_skill_fallback(as_alice, project, tmp_path, monkeypatch):
    monkeypatch.setattr(skills, "SKILLS_DIR", tmp_path / "empty-skills")
    db = SessionLocal()
    try:
        req_id = _req(db, project)
    finally:
        db.close()
    chapter_id = _create_chapter(as_alice, project, req_id, title="通用章节")
    stub = StubLLM([_chapter_output(req_id)])
    monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: stub)
    r = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate", json={})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["revision"]["input_snapshot"]["skill_versions"] == {}
    assert data["skill_versions"] == {}
    assert any("专业包" in warning for warning in data["warnings"])
    assert "water_design_v1" not in stub.calls[0]["system"]


# ---------------------------------------------------------------------------
# B. 反馈事件写入
# ---------------------------------------------------------------------------


def test_feedback_written_on_confirm_reject_and_reextract(as_alice, project, monkeypatch):
    db = SessionLocal()
    try:
        req_ok = _req(db, project)
        req_bad = _req(db, project)
        fact_ok = _fact(db, project, key="bid_deadline")
        fact_bad = _fact(db, project, key="service_duration")
        source = _block(db, project)
        req_re = _req(db, project, quote="投标人应提交勘察设计方案并说明技术路线。", source_ids=[source])
    finally:
        db.close()

    assert as_alice.post(f"/api/v1/requirements/{req_ok}/confirm", json={"decision": "confirm"}).status_code == 200
    assert (
        as_alice.post(
            f"/api/v1/requirements/{req_bad}/confirm",
            json={"decision": "reject", "reason": "该条属于商务条款"},
        ).status_code
        == 200
    )
    assert as_alice.post(f"/api/v1/facts/{fact_ok}/confirm", json={"decision": "confirm"}).status_code == 200
    assert (
        as_alice.post(
            f"/api/v1/facts/{fact_bad}/confirm",
            json={"decision": "reject", "reason": "天数与原文不符"},
        ).status_code
        == 200
    )

    stub = StubLLM(
        [
            {
                "category": "scoring",
                "quote": "投标人应提交勘察设计方案",
                "mandatory": True,
                "is_disqualifying": False,
                "score": "10",
                "interpretation": "需提交勘察设计方案。",
            }
        ]
    )
    monkeypatch.setattr(reextract, "AnthropicCompatClient", lambda *a, **k: stub)
    r = as_alice.post(
        f"/api/v1/requirements/{req_re}/reextract",
        json={"instruction": "按评分项重新识别"},
    )
    assert r.status_code == 200, r.text

    db = SessionLocal()
    try:
        rows = (
            db.query(FeedbackEvent)
            .filter(FeedbackEvent.project_id == UUID(project))
            .order_by(FeedbackEvent.created_at)
            .all()
        )
        got = {(row.object_type, row.action) for row in rows}
        assert ("requirement", "confirm") in got
        assert ("requirement", "reject") in got
        assert ("fact", "confirm") in got
        assert ("fact", "reject") in got
        assert ("requirement", "reextract") in got
        assert any(row.action == "reject" and row.instruction == "该条属于商务条款" for row in rows)
    finally:
        db.close()


def test_feedback_written_on_replan_and_chapter_rewrite(as_alice, project, skill_env, monkeypatch):
    db = SessionLocal()
    try:
        req_id = _req(db, project)
    finally:
        db.close()
    chapter_id = _create_chapter(as_alice, project, req_id)

    replan_stub = StubLLM(
        [
            {
                "title": "勘察设计方案（修订）",
                "objective": "补充地质条件与方案比选。",
                "target_length": 1800,
                "requirement_revision_ids": [req_id],
            }
        ]
    )
    monkeypatch.setattr(chapter_revision_ops, "AnthropicCompatClient", lambda *a, **k: replan_stub)
    r = as_alice.post(
        f"/api/v1/chapters/{chapter_id}/replan", json={"instruction": "补充地质条件"}
    )
    assert r.status_code == 200, r.text

    gen_stub = StubLLM([_chapter_output(req_id)])
    monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: gen_stub)
    r = as_alice.post(
        f"/api/v1/chapters/{chapter_id}/generate", json={"instruction": "质量措施要写三检制"}
    )
    assert r.status_code == 200, r.text

    db = SessionLocal()
    try:
        rows = db.query(FeedbackEvent).filter(FeedbackEvent.project_id == UUID(project)).all()
        got = {(row.object_type, row.action) for row in rows}
        assert ("outline", "replan") in got
        assert ("chapter_block", "rewrite") in got
        rewrite = next(row for row in rows if row.action == "rewrite")
        assert rewrite.instruction == "质量措施要写三检制"
        assert rewrite.skill_version == "1.0.0"
        assert rewrite.model == "stub-model"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# C. 候选生成：追溯、脱敏、无反馈拒绝
# ---------------------------------------------------------------------------


def test_candidate_generation_traces_feedback_and_sanitizes(
    as_alice, skill_env, monkeypatch
):
    r = as_alice.post(
        "/api/v1/projects",
        json={
            "name": "威远县越溪河防洪治理工程勘察设计",
            "engineering_type": "river",
            "service_stage": "初步设计",
        },
    )
    assert r.status_code == 201, r.text
    project = r.json()["id"]
    db = SessionLocal()
    try:
        valid_feedback = _feedback(
            db,
            project,
            instruction="本项目（威远县越溪河项目）应补充3条地质条件说明",
            object_type="outline",
        )
        other_feedback = _feedback(
            db,
            project,
            instruction="质量措施要写三检制",
            object_type="chapter_block",
        )
    finally:
        db.close()

    stub = StubLLM(
        [
            {
                "candidates": [
                    {
                        "type": "prompt",
                        "title": "补充地质条件分析",
                        "content": "勘察类章节应补充地质条件分析，并说明资料缺口与补勘安排。",
                        "rationale": "反馈显示勘察章节对地质条件说明不足。",
                        "source_feedback_ids": [valid_feedback],
                    },
                    {
                        "type": "rule",
                        "title": "来源不明的建议",
                        "content": "这条不应该被保存。",
                        "rationale": "没有引用反馈。",
                        "source_feedback_ids": [str(uuid4())],
                    },
                    {
                        "type": "prompt",
                        "title": "威远县越溪河项目要写3条",
                        "content": "威远县越溪河项目应补充3条地质条件。",
                        "rationale": "直接复制反馈。",
                        "source_feedback_ids": [valid_feedback, other_feedback],
                    },
                ]
            }
        ]
    )
    monkeypatch.setattr(skill_learning, "AnthropicCompatClient", lambda *a, **k: stub)
    r = as_alice.post(
        "/api/v1/skills/water_design_v1/candidates:generate",
        json={"project_id": project, "limit": 20},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["feedback_count"] == 2
    assert len(data["candidates"]) == 1
    candidate = data["candidates"][0]
    assert candidate["status"] == "draft"
    assert candidate["base_version"] == "1.0.0"
    assert candidate["source_feedback_ids"] == [valid_feedback]
    content_text = " ".join(
        [
            candidate["title"],
            candidate["diff_json"].get("content", ""),
            candidate.get("rationale") or "",
        ]
    )
    assert "威远" not in content_text
    assert not any(ch.isdigit() for ch in content_text)
    assert data["dropped"]
    assert {item["reason"].split(":")[0] for item in data["dropped"]} >= {
        "unreferenced_feedback",
        "contains_project_token",
    }

    # 没有反馈的项目必须拒绝，而不是凭空生成
    r = as_alice.post(
        "/api/v1/projects",
        json={"name": "D14无反馈项目", "engineering_type": "river", "service_stage": "初步设计"},
    )
    empty_project = r.json()["id"]
    r = as_alice.post(
        "/api/v1/skills/water_design_v1/candidates:generate",
        json={"project_id": empty_project},
    )
    assert r.status_code == 422
    assert r.json()["code"] == "NO_FEEDBACK"


def test_candidate_generation_requires_admin(as_bob, project, skill_env):
    r = as_bob.post(
        "/api/v1/skills/water_design_v1/candidates:generate",
        json={"project_id": project},
    )
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# D. 审批 → 版本递增 → 旧版 retired → 回滚；reject 必填理由
# ---------------------------------------------------------------------------


def test_approve_increments_version_and_rollback(
    as_alice, as_bob, project, skill_env, monkeypatch
):
    db = SessionLocal()
    try:
        feedback_id = _feedback(db, project, instruction="质量措施要写三检制")
        req_id = _req(db, project)
    finally:
        db.close()
    chapter_id = _create_chapter(as_alice, project, req_id, title="质量保证措施")

    stub = StubLLM(
        [
            {
                "candidates": [
                    {
                        "type": "prompt",
                        "title": "质量措施纳入三检制",
                        "content": "质量保证章节应说明三检制的执行层级、记录与问题闭环。",
                        "rationale": "反馈要求补充三检制。",
                        "source_feedback_ids": [feedback_id],
                    },
                    {
                        "type": "terminology",
                        "title": "校审记录术语约定",
                        "content": "校审记录应区分自校、校核、审核与批准。",
                        "rationale": "反馈涉及校审表述。",
                        "source_feedback_ids": [feedback_id],
                    },
                ]
            }
        ]
    )
    monkeypatch.setattr(skill_learning, "AnthropicCompatClient", lambda *a, **k: stub)
    r = as_alice.post(
        "/api/v1/skills/water_design_v1/candidates:generate",
        json={"project_id": project},
    )
    assert r.status_code == 200, r.text
    candidates = r.json()["candidates"]
    assert len(candidates) == 2
    approve_id = next(c for c in candidates if c["type"] == "prompt")["id"]
    reject_id = next(c for c in candidates if c["type"] == "terminology")["id"]

    # 非管理员不能审批
    r = as_bob.post(f"/api/v1/skills/candidates/{approve_id}/approve")
    assert r.status_code == 403

    # 驳回必须填理由
    r = as_alice.post(f"/api/v1/skills/candidates/{reject_id}/reject", json={"reason": ""})
    assert r.status_code == 422
    assert r.json()["code"] == "REASON_REQUIRED"
    r = as_alice.post(
        f"/api/v1/skills/candidates/{reject_id}/reject",
        json={"reason": "术语已有覆盖，暂不沉淀"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["candidate"]["status"] == "rejected"
    assert r.json()["candidate"]["review_note"] == "术语已有覆盖，暂不沉淀"

    # 审批通过：1.0.0 → 1.0.1，旧版 retired
    r = as_alice.post(f"/api/v1/skills/candidates/{approve_id}/approve")
    assert r.status_code == 200, r.text
    approved = r.json()
    assert approved["previous_version"] == "1.0.0"
    assert approved["version"] == "1.0.1"
    assert approved["skill"]["version"] == "1.0.1"
    assert (skills.SKILLS_DIR / "water_design_v1" / "learned" / "prompt_notes.md").exists()

    r = as_alice.get("/api/v1/skills/water_design_v1/versions")
    versions = {item["version"]: item for item in r.json()}
    assert versions["1.0.0"]["status"] == "retired"
    assert versions["1.0.1"]["status"] == "active"

    # 后续生成记录新版本
    gen_stub = StubLLM([_chapter_output(req_id)])
    monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: gen_stub)
    r = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate", json={})
    assert r.status_code == 200, r.text
    assert r.json()["revision"]["input_snapshot"]["skill_versions"] == {
        "water_design_v1": "1.0.1"
    }
    assert "质量措施纳入三检制" in gen_stub.calls[0]["system"]

    # 回滚到 1.0.0：文件恢复、数据库状态切换，下次生成记录 1.0.0
    r = as_alice.post("/api/v1/skills/water_design_v1/versions/1.0.0:activate")
    assert r.status_code == 200, r.text
    assert r.json()["version"] == "1.0.0"
    assert not (skills.SKILLS_DIR / "water_design_v1" / "learned" / "prompt_notes.md").exists()

    gen_stub2 = StubLLM([_chapter_output(req_id)])
    monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: gen_stub2)
    r = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate", json={})
    assert r.status_code == 200, r.text
    assert r.json()["revision"]["input_snapshot"]["skill_versions"] == {
        "water_design_v1": "1.0.0"
    }


# ---------------------------------------------------------------------------
# E. 确定性审查规则
# ---------------------------------------------------------------------------


def test_deterministic_review_rules(skill_env):
    skill = skills.load_skill("water_design_v1")
    blocks = [
        {"id": "b1", "type": "paragraph", "text": "设计洪水位为 12.5 m，河道宽度约 30 m。"},
        {"id": "b2", "type": "paragraph", "text": "依据 SL/T 808 开展洪水影响评价。"},
        {"id": "b3", "type": "paragraph", "text": "永久工程与围堰施工同步实施。"},
        {"id": "b4", "type": "paragraph", "text": "流量按 20 m³/s 控制，支流按 5 L/s 计。"},
    ]
    issues = skills.review_generated_content(skill, blocks, [])
    codes = {item["code"] for item in issues}
    assert "SKILL_NUMERIC_TERM_UNSUPPORTED" in codes
    assert "SKILL_STANDARD_REF_NO_VERSION" in codes
    assert "SKILL_PERMANENT_TEMP_MIXED" in codes
    assert "SKILL_UNIT_MIXED" in codes
    assert all(item.get("detail", {}).get("rule_source") == "skill" for item in issues)
