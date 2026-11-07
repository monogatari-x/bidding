"""D8 验收测试：P04 目录生成与确认、P05 章节生成白名单/防幻觉、版本递增、409/403。

LLM 全部使用 stub（monkeypatch），不访问真实网关；双库（SQLite/PostgreSQL）均可运行。
"""
import json
from copy import deepcopy
from uuid import UUID, uuid4

import pytest

from app.db import SessionLocal
from app.llm import LLMError, LLMResult
from app.models import (
    Chapter,
    ChapterRevision,
    Document,
    DocumentVersion,
    FactRevision,
    Membership,
    ParseRun,
    RequirementRevision,
    SourceBlock,
)
from app.seed import TENANT_DEMO, USER_BOB
from app.services import chapter_generation as cg


# ---------------------------------------------------------------------------
# 测试辅助
# ---------------------------------------------------------------------------


class StubLLM:
    """按顺序返回预设输出；元素为 Exception 时抛出，模拟网关失败。"""

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def chat(self, system, messages, max_tokens=2048, thinking=False):
        self.calls.append(
            {
                "system": system,
                "messages": messages,
                "max_tokens": max_tokens,
                "thinking": thinking,
            }
        )
        item = self.outputs.pop(0)
        if isinstance(item, Exception):
            raise item
        text = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        return LLMResult(
            text=text,
            thinking="",
            model="stub-model",
            input_tokens=111,
            output_tokens=222,
            raw={},
        )


@pytest.fixture()
def install_stub(monkeypatch):
    def _install(*outputs):
        stub = StubLLM(outputs)
        monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: stub)
        return stub

    return _install


@pytest.fixture()
def project(as_alice):
    r = as_alice.post(
        "/api/v1/projects",
        json={"name": "D8测试项目", "engineering_type": "river", "service_stage": "初步设计"},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _req(
    pid,
    quote,
    *,
    status="candidate",
    category="other",
    source_ids=None,
    mandatory=False,
    disqualifying=False,
    score=None,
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
            mandatory=mandatory,
            is_disqualifying=disqualifying,
            score=score,
            source_ids=source_ids or [],
            status=status,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return str(row.id)
    finally:
        db.close()


def _fact(pid, key, value, *, unit=None, status="candidate", source_ids=None):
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
            conditions={
                "start_event": None,
                "stage": None,
                "condition": None,
                "frequency": None,
                "vertical_datum": None,
                "station": None,
            },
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


def _block(pid, text, page=1, classification='public'):
    db = SessionLocal()
    try:
        doc = Document(
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            role="tender",
            title=f"测试招标文件{page}.pdf",
            classification=classification,
        )
        db.add(doc)
        db.flush()
        ver = DocumentVersion(
            tenant_id=TENANT_DEMO,
            document_id=doc.id,
            revision=1,
            original_filename="t.pdf",
            object_key=f"test/{uuid4()}.pdf",
            sha256="a" * 64,
            size_bytes=len(text.encode("utf-8")),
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
            total_pages=1,
            parsed_pages=1,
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
            content_sha256="b" * 64,
        )
        db.add(block)
        db.commit()
        db.refresh(block)
        return str(block.id)
    finally:
        db.close()


def _chapter(pid, requirement_ids, *, title="项目理解与技术路线", status="draft"):
    db = SessionLocal()
    try:
        row = Chapter(
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            title=title,
            level=1,
            order_no=1,
            objective="说明对本项目的理解与总体技术路线。",
            requirement_revision_ids=requirement_ids,
            target_length=1800,
            status=status,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return str(row.id)
    finally:
        db.close()


def _add_member(pid, role="reviewer", user_id=USER_BOB):
    db = SessionLocal()
    try:
        db.add(
            Membership(
                tenant_id=TENANT_DEMO,
                user_id=user_id,
                project_id=UUID(pid),
                role=role,
            )
        )
        db.commit()
    finally:
        db.close()


def _outline(ids1, ids2, ids3):
    return {
        "chapters": [
            {
                "title": "项目理解与技术路线",
                "objective": "说明项目背景、范围与总体技术路线。",
                "level": 1,
                "order_no": 1,
                "target_length": 1800,
                "requirement_revision_ids": ids1,
            },
            {
                "title": "重点难点及对策",
                "objective": "识别关键技术难点并给出针对性对策。",
                "level": 1,
                "order_no": 2,
                "target_length": 1600,
                "requirement_revision_ids": ids2,
            },
            {
                "title": "质量、进度与成果交付",
                "objective": "说明质量保证、进度安排与成果交付计划。",
                "level": 1,
                "order_no": 3,
                "target_length": 1600,
                "requirement_revision_ids": ids3,
            },
        ]
    }


def _valid_chapter_output(req_id):
    return {
        "blocks": [
            {"id": "b1", "type": "heading", "level": 2, "text": "项目理解"},
            {
                "id": "b2",
                "type": "paragraph",
                "text": "本标段综合治理河长为21.50km，服务期为30日历天。",
            },
            {
                "id": "b3",
                "type": "paragraph",
                "text": "拟先复核基础资料，再开展方案比选与专业校审。",
            },
        ],
        "claims": [
            {
                "id": "c1",
                "block_id": "b2",
                "quote": "本标段综合治理河长为21.50km，服务期为30日历天。",
                "claim_type": "project_fact",
                "source_ids": [],
                "fact_refs": [],
            }
        ],
        "open_questions": [],
        "requirement_responses": [
            {
                "requirement_id": req_id,
                "block_ids": ["b2", "b3"],
                "coverage": "partial",
                "note": "已覆盖总体理解，专业细节待补充。",
            }
        ],
    }


# ---------------------------------------------------------------------------
# P04 目录
# ---------------------------------------------------------------------------


def test_outline_generate_filters_whitelist_and_confirm(as_alice, project, install_stub):
    r1 = _req(project, "完成初步设计阶段的勘察设计工作", status="candidate")
    r2 = _req(project, "设计成果须通过专家评审", status="candidate", category="deliverable")
    r3 = _req(project, "投标人须具备水利行业乙级及以上资质", status="candidate", category="eligibility")
    stub = install_stub(_outline([r1, r2], [r2, "00000000-0000-4000-8000-00000000dead"], [r3]))

    resp = as_alice.post(f"/api/v1/projects/{project}/outline:generate", json={"chapter_count": 3})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert len(data["chapters"]) == 3
    assert [c["order_no"] for c in data["chapters"]] == [1, 2, 3]
    assert data["chapters"][0]["requirement_count"] == 2
    assert data["chapters"][1]["requirement_count"] == 1
    assert data["chapters"][2]["requirement_count"] == 1
    assert data["usage"]["input_tokens"] == 111
    assert data["usage"]["output_tokens"] == 222
    joined = " ".join(data["warnings"])
    assert "未确认要求 3 条" in joined
    assert "白名单" in joined
    assert stub.calls and stub.calls[0]["thinking"] is False
    # 模型只能收到白名单 ID
    prompt = stub.calls[0]["messages"][0]["content"]
    assert r1 in prompt and r2 in prompt and r3 in prompt
    assert "00000000-0000-4000-8000-00000000dead" not in prompt

    listed = as_alice.get(f"/api/v1/projects/{project}/chapters").json()
    assert len(listed) == 3
    assert [c["title"] for c in listed] == [
        "项目理解与技术路线",
        "重点难点及对策",
        "质量、进度与成果交付",
    ]

    # 三章必须逐一确认
    ids = [c["id"] for c in listed]
    bad = as_alice.post(f"/api/v1/projects/{project}/outline:confirm", json={"chapter_ids": ids[:2]})
    assert bad.status_code == 422 and bad.json()["code"] == "OUTLINE_INCOMPLETE"
    ok = as_alice.post(f"/api/v1/projects/{project}/outline:confirm", json={"chapter_ids": ids})
    assert ok.status_code == 200, ok.text
    assert ok.json()["confirmed"] == 3
    assert all(c["status"] == "confirmed" for c in ok.json()["chapters"])

    # 已确认后禁止重新生成
    again = as_alice.post(f"/api/v1/projects/{project}/outline:generate", json={})
    assert again.status_code == 409 and again.json()["code"] == "OUTLINE_CONFIRMED"


def test_outline_uses_confirmed_only_when_enough(as_alice, project, install_stub):
    confirmed = [
        _req(project, f"已确认要求{i}", status="confirmed", category="service") for i in range(10)
    ]
    candidate = _req(project, "未确认的候选要求", status="candidate")
    stub = install_stub(_outline([candidate], [confirmed[0]], [confirmed[1]]))

    # D9 起默认走真实目录规划；本用例测 D8 的 3 章快速演示口径，显式传 chapter_count=3
    resp = as_alice.post(
        f"/api/v1/projects/{project}/outline:generate", json={"chapter_count": 3}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    prompt = stub.calls[0]["messages"][0]["content"]
    assert candidate not in prompt
    assert confirmed[0] in prompt
    # 候选 ID 不在白名单 → 被剔除，并给出警告
    assert data["chapters"][0]["requirement_count"] == 0
    assert any("白名单" in w for w in data["warnings"])
    assert any("已确认要求" in w for w in data["warnings"])


def test_outline_generate_no_requirements(as_alice, project, install_stub):
    install_stub()
    resp = as_alice.post(f"/api/v1/projects/{project}/outline:generate", json={})
    assert resp.status_code == 422
    assert resp.json()["code"] == "NO_REQUIREMENTS"


def test_outline_wrong_chapter_count_rejected(as_alice, project, install_stub):
    _req(project, "要求")
    install_stub()
    resp = as_alice.post(f"/api/v1/projects/{project}/outline:generate", json={"chapter_count": 5})
    assert resp.status_code == 422
    assert resp.json()["code"] == "CHAPTER_COUNT_FIXED"


# ---------------------------------------------------------------------------
# P05 章节生成：白名单与防幻觉
# ---------------------------------------------------------------------------


def test_chapter_generate_blocks_invalid_refs_and_fabricated_numbers(
    as_alice, project, install_stub
):
    block_id = _block(project, "本标段综合治理河长为21.50km，服务期为30日历天。")
    req_id = _req(project, "综合治理河长21.50km，服务期30日历天", source_ids=[block_id])
    fact1 = _fact(project, "project_scale", "21.50", unit="km", status="confirmed", source_ids=[block_id])
    fact2 = _fact(project, "service_duration", "30", unit="日历天", status="confirmed")
    chapter_id = _chapter(project, [req_id])

    fake_source = str(uuid4())
    fake_fact = str(uuid4())
    fake_req = str(uuid4())
    output = {
        "blocks": [
            {"id": "b1", "type": "heading", "level": 2, "text": "项目理解"},
            {
                "id": "b2",
                "type": "paragraph",
                "text": "本标段综合治理河长为21.50km，服务期为30日历天。",
            },
            {
                "id": "b3",
                "type": "paragraph",
                "text": "拟投入专业人员12人，确保工期99999天完成。",
            },
            {
                "id": "b4",
                "type": "list",
                "ordered": False,
                "items": ["拟先复核基础资料。", "采用三级校审。"],
            },
            {
                "id": "b5",
                "type": "table",
                "caption": "人员配置",
                "headers": ["岗位", "职责"],
                "rows": [["项目负责人", "总体协调"]],
            },
        ],
        "claims": [
            {
                "id": "c1",
                "block_id": "b2",
                "quote": "本标段综合治理河长为21.50km，服务期为30日历天。",
                "claim_type": "project_fact",
                "source_ids": [block_id, fake_source],
                "fact_refs": [fact1, fake_fact],
            },
            {
                "id": "c2",
                "block_id": "b3",
                "quote": "拟投入专业人员12人，确保工期99999天完成。",
                "claim_type": "proposed_method",
                "source_ids": [fake_source],
                "fact_refs": [],
            },
            {
                "id": "c3",
                "block_id": "b4",
                "quote": "这句话不在原文里",
                "claim_type": "proposed_method",
                "source_ids": [],
                "fact_refs": [],
            },
        ],
        "open_questions": [{"question": "人员配置需与项目负责人确认", "block_id": "b3"}],
        "requirement_responses": [
            {
                "requirement_id": req_id,
                "block_ids": ["b2"],
                "coverage": "partial",
                "note": "已响应治理范围，服务期细节待复核。",
            },
            {
                "requirement_id": fake_req,
                "block_ids": ["b2"],
                "coverage": "addressed",
                "note": "伪造要求",
            },
        ],
    }
    stub = install_stub(output)

    resp = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    rev = data["revision"]
    assert rev["revision"] == 1
    assert rev["status"] == "draft"
    assert rev["source_state"] == "needs_check"
    assert rev["input_tokens"] == 111 and rev["output_tokens"] == 222
    assert stub.calls[0]["thinking"] is False

    # 引用/事实白名单：非法 ID 被剔除，合法保留
    assert len(rev["claims"]) == 1
    claim = rev["claims"][0]
    assert claim["source_ids"] == [block_id]
    assert claim["fact_refs"] == [fact1]
    assert fake_source not in json.dumps(rev["claims"])
    assert fake_fact not in json.dumps(rev["claims"])

    codes = {i["code"] for i in data["issues"]}
    assert "INVALID_SOURCE_ID" in codes
    assert "INVALID_FACT_REF" in codes
    assert "CLAIM_QUOTE_MISMATCH" in codes
    assert "INVALID_REQUIREMENT_ID" in codes
    assert "FABRICATED_NUMBER" in codes
    assert "CLAIM_FABRICATED_NUMBER" in codes

    # 编造数值被替换，正文不再保留 99999 / 12
    blocks = {b["id"]: b for b in rev["blocks"]}
    assert "b3" not in blocks
    assert "99999" not in json.dumps(rev["blocks"], ensure_ascii=False)
    assert "12" not in json.dumps(rev["blocks"], ensure_ascii=False)
    # D33/B2：首次生成没有上一有效稿 → 失败块从正文移除（标题保留），占位不落正文。
    assert "b3" not in blocks
    assert cg.REGEN_REQUIRED_TEXT not in json.dumps(rev["blocks"], ensure_ascii=False)
    assert any(i['code'] == 'EVIDENCE_REGEN_REQUIRED' and i['status'] == 'found' for i in data['issues'])
    removed = next(i for i in data['issues'] if i['code'] == 'GENERATION_FAILED_BLOCK_REMOVED')
    assert removed['status'] == 'applied' and removed['block_id'] == 'b3'
    assert any(q.get('category') == 'generation_failed' and q.get('block_id') == 'b3'
               for q in data['open_questions'])
    # 真实数值保留（事实/证据支撑）
    assert "21.50" in blocks["b2"]["text"] and "30" in blocks["b2"]["text"]

    # open_questions 包含模型自报 + 服务端数值问题
    questions = " ".join(q["question"] for q in data["open_questions"])
    assert "人员配置需与项目负责人确认" in questions
    assert "99999" in questions

    # 快照字段齐全
    snap = rev["input_snapshot"]
    for key in (
        "requirement_revision_ids",
        "fact_revision_ids",
        "source_block_ids",
        "model",
        "prompt_hash",
        "schema_version",
        "scope_hash",
        "skill_versions",
    ):
        assert key in snap
    assert snap["requirement_revision_ids"] == [req_id]
    assert set(snap["fact_revision_ids"]) == {fact1, fact2}
    assert snap["source_block_ids"] == [block_id]
    # D14：有专业包时记录版本；缺失时为空对象（本断言不绑定具体版本号）
    assert isinstance(snap["skill_versions"], dict)
    if snap["skill_versions"]:
        assert snap["skill_versions"].get("water_design_v1")

    # 证据面板数据
    evidence = as_alice.get(f"/api/v1/chapter-revisions/{rev['id']}/evidence").json()
    assert [s["id"] for s in evidence["sources"]] == [block_id]
    assert evidence["sources"][0]["page_no"] == 1
    assert {f["id"] for f in evidence["facts"]} == {fact1, fact2}


def test_chapter_numeric_must_match_cited_source(as_alice, project, install_stub):
    """数值虽在项目资料中出现，但不在该段引用的来源/事实中 → 仍要拦截。"""
    block_a = _block(project, "勘察设计服务期为45日历天。", page=1)
    block_c = _block(project, "参考资料中另有99天的示例说明。", page=2)
    req_id = _req(project, "服务期45日历天", source_ids=[block_a, block_c])
    fact_id = _fact(
        project, "service_duration", "45", unit="日历天", status="confirmed", source_ids=[block_a]
    )
    chapter_id = _chapter(project, [req_id])
    output = {
        "blocks": [
            {"id": "b1", "type": "paragraph", "text": "本项目服务期为99日历天。"},
        ],
        "claims": [
            {
                "id": "c1",
                "block_id": "b1",
                "quote": "本项目服务期为99日历天。",
                "claim_type": "project_fact",
                "source_ids": [block_a],
                "fact_refs": [fact_id],
            }
        ],
        "open_questions": [],
        "requirement_responses": [
            {"requirement_id": req_id, "block_ids": ["b1"], "coverage": "partial", "note": "待核"}
        ],
    }
    install_stub(output)
    resp = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    # D33/B2：唯一正文块清洗后为空且无旧稿可沿用 → 整块移除，占位不落正文。
    assert data["revision"]["blocks"] == []
    assert "99" not in json.dumps(data["revision"]["blocks"], ensure_ascii=False)
    assert any(i['code'] == 'EVIDENCE_REGEN_REQUIRED' and i['status'] == 'found' for i in data['issues'])
    removed = next(i for i in data['issues'] if i['code'] == 'GENERATION_FAILED_BLOCK_REMOVED')
    assert removed['block_id'] == 'b1' and removed['status'] == 'applied'
    assert any(q.get('category') == 'generation_failed' for q in data['open_questions'])
    codes = {i["code"] for i in data["issues"]}
    assert "UNSUPPORTED_BY_CITED_SOURCE" in codes
    assert "CLAIM_UNSUPPORTED_NUMBER" in codes
    assert data["revision"]["claims"] == []
    assert any("99" in q["question"] for q in data["open_questions"])


def test_chapter_revision_increment_and_manual_edit_conflict(
    as_alice, project, install_stub
):
    block_id = _block(project, "综合治理河长为21.50km，服务期为30日历天。")
    req_id = _req(project, "治理河长21.50km，服务期30日历天", source_ids=[block_id])
    fact1 = _fact(project, "project_scale", "21.50", unit="km", status="confirmed")
    fact2 = _fact(project, "service_duration", "30", unit="日历天", status="confirmed")
    chapter_id = _chapter(project, [req_id])

    output = _valid_chapter_output(req_id)
    output["claims"][0]["source_ids"] = [block_id]
    output["claims"][0]["fact_refs"] = [fact1, fact2]
    install_stub(output, output, output)

    first = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate")
    assert first.status_code == 200, first.text
    assert first.json()["revision"]["revision"] == 1
    second = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate")
    assert second.status_code == 200, second.text
    v2 = second.json()["revision"]
    assert v2["revision"] == 2

    revisions = as_alice.get(f"/api/v1/chapters/{chapter_id}/revisions").json()
    assert [r["revision"] for r in revisions] == [2, 1]

    content = v2["content_json"]
    content["blocks"][1]["text"] += "（人工补充说明）"
    stale = as_alice.patch(
        f"/api/v1/chapter-revisions/{v2['id']}",
        json={"content_json": content, "base_revision": 1},
    )
    assert stale.status_code == 409 and stale.json()["code"] == "REVISION_CONFLICT"

    old = as_alice.get(f"/api/v1/chapter-revisions/{revisions[1]['id']}").json()
    stale_old = as_alice.patch(
        f"/api/v1/chapter-revisions/{old['id']}",
        json={"content_json": content, "base_revision": 1},
    )
    assert stale_old.status_code == 409

    saved = as_alice.patch(
        f"/api/v1/chapter-revisions/{v2['id']}",
        json={"content_json": content, "base_revision": 2},
    )
    assert saved.status_code == 200, saved.text
    v3 = saved.json()
    assert v3["revision"] == 3
    assert v3["base_revision"] == 2
    assert v3["model"] == "manual"
    assert "人工补充说明" in v3["blocks"][1]["text"]
    # 旧版本不被覆盖
    old_again = as_alice.get(f"/api/v1/chapter-revisions/{revisions[1]['id']}").json()
    assert old_again["revision"] == 1
    assert "人工补充说明" not in old_again["blocks"][1]["text"]


def test_generation_failure_falls_back_to_prior_revision_block(as_alice, project, install_stub):
    """D33/B2：再生成失败时沿用同章上一有效稿的同位置块，并重映射其 claims。"""
    block_id = _block(project, "综合治理河长为21.50km，服务期为30日历天。")
    req_id = _req(project, "治理河长21.50km，服务期30日历天", source_ids=[block_id])
    fact1 = _fact(project, "project_scale", "21.50", unit="km", status="confirmed")
    fact2 = _fact(project, "service_duration", "30", unit="日历天", status="confirmed")
    chapter_id = _chapter(project, [req_id])
    good = _valid_chapter_output(req_id)
    good["claims"][0]["source_ids"] = [block_id]
    good["claims"][0]["fact_refs"] = [fact1, fact2]
    bad = deepcopy(good)
    bad["blocks"][1]["text"] = "本标段服务期为99999日历天。"
    bad["claims"][0]["quote"] = "本标段服务期为99999日历天。"
    install_stub(good, bad)

    first = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate")
    assert first.status_code == 200, first.text
    assert first.json()["revision"]["revision"] == 1

    second = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate")
    assert second.status_code == 200, second.text
    rev2 = second.json()["revision"]
    assert rev2["revision"] == 2
    blocks = {block["id"]: block for block in rev2["blocks"]}
    # b2 沿用第 1 版已验证正文，占位不进入正文
    assert blocks["b2"]["text"] == good["blocks"][1]["text"]
    assert cg.REGEN_REQUIRED_TEXT not in json.dumps(rev2["blocks"], ensure_ascii=False)
    fallback = next(i for i in second.json()["issues"] if i["code"] == "GENERATION_FALLBACK_TO_PRIOR")
    assert fallback["status"] == "applied" and fallback["block_id"] == "b2"
    assert fallback["detail"]["source_revision"] == 1
    # claims 一并沿用并重映射到新块
    carried = [claim for claim in rev2["claims"] if claim["block_id"] == "b2"]
    assert carried and carried[0]["fact_refs"] == [fact1, fact2]
    assert "@1" in carried[0]["id"]
    # 被沿用块来自已通过校验旧稿：不再产生“首次失败移除”问题
    assert not any(i["code"] == "GENERATION_FAILED_BLOCK_REMOVED" for i in second.json()["issues"])
    # D34/B3：针对未采纳新稿尝试的 issue 需注记已被旧稿顶替，且不得伪标 verified
    superseded = [
        issue for issue in second.json()["issues"]
        if issue.get("block_id") == "b2"
        and (issue.get("detail") or {}).get("superseded_by_fallback")
    ]
    assert superseded
    for issue in superseded:
        assert issue["status"] != "verified"
        assert issue["detail"]["fallback_source_revision"] == 1


def test_table_sequence_column_is_not_treated_as_number_claim(
    as_alice, project, install_stub
):
    """表格“序号”列是行号，不应被当成事实数值拦截。"""
    block_id = _block(project, "本工程为河道治理项目。", page=1)
    req_id = _req(project, "完成河道治理设计", source_ids=[block_id])
    _fact(project, "project_scale", "综合治理河道", status="confirmed")
    chapter_id = _chapter(project, [req_id])
    output = {
        "blocks": [
            {
                "id": "b1",
                "type": "table",
                "caption": "建设内容表",
                "headers": ["序号", "建设内容", "规模"],
                "rows": [
                    ["1", "综合治理河长", "21.50km"],
                    ["4", "新建梯步", "32处"],
                    ["6", "箱涵", "3座"],
                ],
            }
        ],
        "claims": [],
        "open_questions": [],
        "requirement_responses": [
            {"requirement_id": req_id, "block_ids": ["b1"], "coverage": "partial", "note": "待核"}
        ],
    }
    install_stub(output)
    resp = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate")
    assert resp.status_code == 200, resp.text
    # D33/B2：全部单元格清洗后为空 → 整表移除并登记 blocker，占位不落正文。
    assert resp.json()["revision"]["blocks"] == []
    assert cg.REGEN_REQUIRED_TEXT not in json.dumps(resp.json()["revision"]["blocks"], ensure_ascii=False)
    issues = resp.json()["issues"]
    assert any(i["code"] == "GENERATION_FAILED_BLOCK_REMOVED" for i in issues)
    codes = {i["code"] for i in issues}
    assert "FABRICATED_NUMBER" in codes
    redacted_numbers = set()
    for issue in issues:
        redacted_numbers.update((issue.get("detail") or {}).get("numbers") or [])
    assert not ({"1", "4", "6"} & redacted_numbers), redacted_numbers


def test_manual_edit_carries_unresolved_issues(as_alice, project, install_stub):
    block_id = _block(project, "勘察设计服务期为45日历天。")
    req_id = _req(project, "服务期45日历天", source_ids=[block_id])
    chapter_id = _chapter(project, [req_id])
    install_stub(
        {
            "blocks": [
                {"id": "b1", "type": "paragraph", "text": "本工程工期99999天。"},
                {"id": "b2", "type": "paragraph", "text": "拟按合同约定配置勘察设计人员。"},
            ],
            "claims": [],
            "open_questions": [],
            "requirement_responses": [
                {"requirement_id": req_id, "block_ids": ["b1", "b2"], "coverage": "partial", "note": "待核"}
            ],
        }
    )
    gen = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate")
    assert gen.status_code == 200, gen.text
    rev = gen.json()["revision"]
    assert rev["issues"] and rev["open_questions"]
    assert any(i["code"] == "FABRICATED_NUMBER" for i in rev["issues"])

    content = rev["content_json"]
    content["blocks"][0]["text"] += "（人工补充说明）"
    saved = as_alice.patch(
        f"/api/v1/chapter-revisions/{rev['id']}",
        json={"content_json": content, "base_revision": rev["revision"]},
    )
    assert saved.status_code == 200, saved.text
    v2 = saved.json()
    assert v2["revision"] == rev["revision"] + 1
    assert any(
        i["code"] == "FABRICATED_NUMBER" and i.get("carried_from_revision") == rev["revision"]
        for i in v2["issues"]
    )
    assert v2["open_questions"]
    assert v2["source_state"] == "needs_check"


def test_chapter_generation_retries_and_reports_real_error(as_alice, project, install_stub):
    block_id = _block(project, "综合治理河长为21.50km，服务期为30日历天。")
    req_id = _req(project, "治理河长21.50km，服务期30日历天", source_ids=[block_id])
    _fact(project, "project_scale", "21.50", unit="km", status="confirmed")
    _fact(project, "service_duration", "30", unit="日历天", status="confirmed")
    chapter_id = _chapter(project, [req_id])

    output = _valid_chapter_output(req_id)
    output["claims"][0]["source_ids"] = [block_id]
    output["claims"][0]["fact_refs"] = []
    stub = install_stub(LLMError("LLM_NETWORK_ERROR", "模型网关连接失败：ConnectError"), output)

    ok = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate")
    assert ok.status_code == 200, ok.text
    assert len(stub.calls) == 2
    assert ok.json()["usage"]["retries"] == 1

    stub2 = install_stub(
        LLMError("LLM_API_ERROR", "模型网关返回 503：busy", status=503),
        LLMError("LLM_API_ERROR", "模型网关返回 503：busy", status=503),
    )
    bad = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate")
    assert bad.status_code == 502
    assert bad.json()["code"] == "LLM_API_ERROR"
    assert "503" in bad.json()["message"]
    assert len(stub2.calls) == 2


def test_chapter_generate_invalid_json_twice_returns_502(as_alice, project, install_stub):
    req_id = _req(project, "要求")
    chapter_id = _chapter(project, [req_id])
    stub = install_stub("不是 JSON", "还不是 JSON")
    resp = as_alice.post(f"/api/v1/chapters/{chapter_id}/generate")
    assert resp.status_code == 502
    assert resp.json()["code"] == "LLM_OUTPUT_INVALID"
    assert len(stub.calls) == 2


# ---------------------------------------------------------------------------
# 权限 / 编辑
# ---------------------------------------------------------------------------


def test_chapter_permissions(as_alice, as_bob, as_carol, project, install_stub):
    req_id = _req(project, "要求")
    chapter_id = _chapter(project, [req_id])
    _add_member(project, role="reviewer", user_id=USER_BOB)
    install_stub(_outline([req_id], [req_id], [req_id]))

    assert as_bob.get(f"/api/v1/projects/{project}/chapters").status_code == 200
    assert as_bob.get(f"/api/v1/chapters/{chapter_id}").status_code == 200
    assert as_bob.post(f"/api/v1/chapters/{chapter_id}/generate").status_code == 403
    assert as_bob.post(f"/api/v1/projects/{project}/outline:generate", json={}).status_code == 403
    assert as_bob.post(
        f"/api/v1/projects/{project}/outline:confirm", json={"chapter_ids": [chapter_id]}
    ).status_code == 403

    assert as_carol.get(f"/api/v1/projects/{project}/chapters").status_code == 403
    assert as_carol.post(f"/api/v1/chapters/{chapter_id}/generate").status_code == 403

    # reviewer 不能在目录里改标题（owner/admin 才能）
    assert as_bob.patch(
        f"/api/v1/chapters/{chapter_id}", json={"title": "越权修改"}
    ).status_code == 403

    # 人工编辑：writer 起；reviewer 403
    db = SessionLocal()
    try:
        rev = ChapterRevision(
            tenant_id=TENANT_DEMO,
            chapter_id=UUID(chapter_id),
            revision=1,
            content_json={"blocks": [{"id": "b1", "type": "paragraph", "text": "原文"}]},
            input_snapshot={},
            model="stub",
            status="draft",
            source_state="none",
            issues=[],
            open_questions=[],
        )
        db.add(rev)
        db.commit()
        rev_id = str(rev.id)
    finally:
        db.close()
    assert as_bob.patch(
        f"/api/v1/chapter-revisions/{rev_id}",
        json={"content_json": {"blocks": [{"id": "b1", "type": "paragraph", "text": "x"}]}, "base_revision": 1},
    ).status_code == 403

    # owner 可以改目录字段
    saved = as_alice.patch(
        f"/api/v1/chapters/{chapter_id}",
        json={"title": "项目理解与技术路线（修订）", "target_length": 2200},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["title"] == "项目理解与技术路线（修订）"
    assert saved.json()["target_length"] == 2200

    empty = as_alice.patch(f"/api/v1/chapters/{chapter_id}", json={"title": "   "})
    assert empty.status_code == 422 and empty.json()["code"] == "TITLE_REQUIRED"


def test_chapter_patch_requirement_must_belong_to_project(
    as_alice, project, install_stub
):
    req_id = _req(project, "本项目要求")
    chapter_id = _chapter(project, [req_id])
    other = as_alice.post(
        "/api/v1/projects",
        json={"name": "另一个项目", "engineering_type": "river", "service_stage": "初步设计"},
    ).json()
    foreign_req = _req(other["id"], "别的项目的要求")

    bad = as_alice.patch(
        f"/api/v1/chapters/{chapter_id}",
        json={"requirement_revision_ids": [foreign_req]},
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "REQUIREMENT_NOT_IN_PROJECT"

    good = as_alice.patch(
        f"/api/v1/chapters/{chapter_id}",
        json={"requirement_revision_ids": [req_id]},
    )
    assert good.status_code == 200
    assert good.json()["requirement_revision_ids"] == [req_id]
