"""D17 验收测试：完整取证 / 数值一致性 / 范围锁定 / 引用真实性 / 问题单状态 / 覆盖分母 / 越界实体。

LLM 一律 stub，不访问真实网关；SQLite 与 PostgreSQL bid_poc_test 双库可跑。
"""
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.db import SessionLocal
from app.llm import LLMResult
from app.models import (
    Chapter,
    ChapterRevision,
    Document,
    DocumentVersion,
    ExportJob,
    FactRevision,
    Project,
    SourceBlock,
)
from app.seed import TENANT_DEMO, USER_ALICE
from app.services import chapter_generation as cg
from app.services import consistency_rules
from app.services import docx_export
from app.services import fact_completeness as fc
from app.services import foreign_entity
from app.services import issue_state
from app.services import outline_plan
from app.services import scope_lock
from app.services import style_lint

SAMPLE = (
    "2.2建设规模及内容：本工程综合治理越西河河长14.07km，疏浚平整河道13.1km，"
    "新建堤防25.30km，基础加固0.562km，共分2段，主要建设内容如下："
    "（1）越西五里河汇口至瑞青大桥治理河长6.065km，疏浚平整河道5.1km，新建堤防10.20km，基础加固0.562km。"
    "（2）越西河河东大桥至瓦岩沟汇口段治理河长8.0km，疏浚平整河道8.0km，新建堤防14.09km。"
    "2.3 标段划分：一个标段。"
)
SAMPLE_MISSING_SEGMENT2 = (
    "本工程新建堤防25.30km，共分2段，主要建设内容如下："
    "（1）甲段治理河长6.065km，疏浚平整河道5.1km，新建堤防10.20km。"
    "（2）乙段治理河长8.0km，疏浚平整河道8.0km，新建堤防14.09km。"
    "2.3 标段划分：一个标段。"
)


class StubLLM:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def chat(self, system, messages, max_tokens=2048, thinking=False):
        self.calls.append({"system": system, "messages": messages})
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
        json={
            "name": "D17测试项目-甲县防洪治理工程",
            "engineering_type": "river",
            "service_stage": "实施阶段",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _facts(values):
    return [
        {
            "id": str(uuid4()),
            "key": key,
            "object_label": label,
            "value": value,
            "unit": unit,
            "conditions": conditions or {},
            "source_ids": [str(uuid4())],
            "status": "candidate",
        }
        for key, label, value, unit, conditions in values
    ]


def _scale_facts():
    return _facts(
        [
            ("embankment_length", "新建堤防（总）", "25.30", "km", {"total": True}),
            ("embankment_length", "新建堤防（第1段）", "10.20", "km", {"total": False, "segment": "1"}),
            ("embankment_length", "新建堤防（第2段）", "14.09", "km", {"total": False, "segment": "2"}),
            ("river_length", "治理河长（总）", "14.07", "km", {"total": True}),
            ("river_length", "治理河长（第1段）", "6.065", "km", {"total": False, "segment": "1"}),
            ("river_length", "治理河长（第2段）", "8.0", "km", {"total": False, "segment": "2"}),
        ]
    )


# ---------------------------------------------------------------------------
# A1 分段枚举完整性 / 跨页
# ---------------------------------------------------------------------------


def test_parse_two_segments_from_full_text():
    facts = fc.extract_scale_facts_from_document(SAMPLE)
    embankment = [
        item for item in facts if item["key"] == "embankment_length"
    ]
    assert len(embankment) == 3  # 总量 + 两段
    assert {item["conditions"].get("segment") for item in embankment} == {None, "1", "2"}
    assert {item["value"] for item in embankment} == {"25.30", "10.20", "14.09"}
    assert any(item["conditions"].get("total") for item in embankment)
    assert any(item["conditions"].get("segment_name") for item in embankment)


def test_parse_cross_page_segment_value():
    # 第 1 段“新建堤防”被拆到两页：上一页以“新建堤防”结尾，下一页以“10.20km”开头
    page9 = "共分2段：（1）甲段治理河长6.065km，疏浚平整河道5.1km，新建堤防"
    page10 = "10.20km，基础加固0.562km。（2）乙段治理河长8.0km，疏浚平整河道8.0km，新建堤防14.09km。"
    facts = fc.extract_scale_facts_from_document(page9 + "\n" + page10)
    embankment = [item for item in facts if item["key"] == "embankment_length"]
    assert {item["value"] for item in embankment} >= {"10.20", "14.09"}


def test_cross_page_append_includes_next_page():
    version = uuid4()
    blocks = [
        SimpleNamespace(id=uuid4(), page_no=9, document_version_id=version, text="第一段新建堤防"),
        SimpleNamespace(id=uuid4(), page_no=10, document_version_id=version, text="10.20km。"),
        SimpleNamespace(id=uuid4(), page_no=11, document_version_id=version, text="其他"),
    ]
    selected = fc.cross_page_append(blocks, blocks[0])
    assert [block.page_no for block in selected] == [9, 10]


def test_segment_gap_detected_when_missing_segment_mentions_metric():
    facts = [
        {"key": "embankment_length", "conditions": {"segment": "1"}, "value": "10.20"},
    ]
    gaps = fc.check_segment_completeness(facts, SAMPLE_MISSING_SEGMENT2)
    gap = next(item for item in gaps if item["key"] == "embankment_length")
    assert gap["declared_segments"] == 2
    assert gap["missing_segments"] == [2]
    assert "缺第 [2] 段" in gap["detail"]


def test_no_gap_when_missing_segment_does_not_mention_metric():
    text = (
        "共分2段："
        "（1）甲段治理河长6.065km，新建堤防10.20km。"
        "（2）乙段治理河长8.0km，疏浚平整河道8.0km。"
        "2.3 标段划分：一个标段。"
    )
    facts = [
        {"key": "embankment_length", "conditions": {"segment": "1"}, "value": "10.20"},
        {"key": "river_length", "conditions": {"segment": "1"}, "value": "6.065"},
        {"key": "river_length", "conditions": {"segment": "2"}, "value": "8.0"},
        {"key": "dredging_length", "conditions": {"segment": "2"}, "value": "8.0"},
    ]
    gaps = fc.check_segment_completeness(facts, text)
    assert not any(gap["key"] == "embankment_length" for gap in gaps)


def test_targeted_reextract_success_and_quote_backlink():
    gap = {
        "key": "embankment_length",
        "missing_segments": [2],
        "declared_segments": 2,
    }
    corpus = "（2）乙段治理河长8.0km，疏浚平整河道8.0km，新建堤防14.09km。"
    stub = StubLLM(
        [
            [
                {
                    "key": "embankment_length",
                    "segment": "2",
                    "value": "14.09",
                    "unit": "km",
                    "quote": "新建堤防14.09km",
                }
            ]
        ]
    )
    outcome = fc.targeted_reextract(stub, corpus, gap, existing=[], declared=2)
    assert outcome["error"] is None
    assert outcome["items"][0]["value"] == "14.09"


def test_targeted_reextract_rejects_unlinked_quote():
    gap = {"key": "embankment_length", "missing_segments": [2], "declared_segments": 2}
    stub = StubLLM(
        [
            [
                {
                    "key": "embankment_length",
                    "segment": "2",
                    "value": "14.09",
                    "unit": "km",
                    "quote": "原文里根本没有这句话",
                }
            ]
        ]
    )
    outcome = fc.targeted_reextract(stub, "（2）乙段新建堤防14.09km。", gap, existing=[])
    assert outcome["items"] == []


def test_fact_status_conflict_and_gap_accepted_by_db(project):
    db = SessionLocal()
    try:
        for status in ("conflict", "gap"):
            row = FactRevision(
                logical_id=uuid4(),
                revision=1,
                tenant_id=TENANT_DEMO,
                project_id=UUID(project),
                scope_type="project_common",
                key="embankment_length",
                object_label=f"状态测试-{status}",
                value_type="decimal",
                value="1.0",
                unit="km",
                conditions={},
                claim_type="source_fact",
                source_ids=[],
                status=status,
            )
            db.add(row)
        db.commit()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# B 数值一致性
# ---------------------------------------------------------------------------


def test_embankment_total_vs_segments_is_conflict():
    results = consistency_rules.check_numeric_consistency(_scale_facts())
    item = next(r for r in results if r["metric"] == "embankment_length")
    assert item["status"] == "conflict"
    assert item["sum"] == "24.29"
    assert item["diff"] == "1.01"
    assert item["relative_diff"] == pytest.approx(0.039921, abs=1e-5)


def test_river_total_vs_segments_is_rounding_not_conflict():
    results = consistency_rules.check_numeric_consistency(_scale_facts())
    item = next(r for r in results if r["metric"] == "river_length")
    assert item["status"] == "rounding"
    assert item["sum"] == "14.065"
    assert item["diff"] == "0.005"


def test_conflict_and_rounding_are_never_mixed():
    results = consistency_rules.check_numeric_consistency(_scale_facts())
    statuses = {item["metric"]: item["status"] for item in results}
    assert statuses["embankment_length"] == "conflict"
    assert statuses["river_length"] == "rounding"
    assert consistency_rules.conflicts(results)[0]["metric"] == "embankment_length"
    assert consistency_rules.roundings(results)[0]["metric"] == "river_length"


def test_conflict_marked_in_body_has_no_issue():
    results = consistency_rules.check_numeric_consistency(_scale_facts())
    text = (
        "新建堤防原文总长25.30km，两段分别为10.20km和14.09km，合计24.29km，"
        "相差1.01km，存在冲突，以澄清为准。"
    )
    issues = consistency_rules.detect_unmarked_conflicts([("b1", text)], results)
    assert issues == []


def test_conflict_annotated_in_separate_paragraph_is_ok():
    results = consistency_rules.check_numeric_consistency(_scale_facts())
    blocks = [
        ("b1", "新建堤防总长25.30km。"),
        ("b2", "分段合计10.20km加14.09km为24.29km，与总量相差1.01km，以澄清为准。"),
    ]
    assert consistency_rules.detect_unmarked_conflicts(blocks, results) == []


def test_conflict_claimed_consistent_is_blocker():
    results = consistency_rules.check_numeric_consistency(_scale_facts())
    text = "新建堤防总长25.30km，两段合计24.29km，两段合计与总规模一致。"
    issues = consistency_rules.detect_unmarked_conflicts([("b1", text)], results)
    assert len(issues) == 1
    assert issues[0]["code"] == "CONFLICT_VALUE_UNMARKED"
    assert issues[0]["severity"] == "blocker"


def test_conflict_cross_sentence_full_disclosure_in_same_paragraph_is_ok():
    """rev10 s1b2 原文：总量/两段在首句，合计/差值/采用口径在下一句，同一段内完整披露。"""
    results = consistency_rules.check_numeric_consistency(_scale_facts())
    text = (
        "新建堤防总量按25.30km控制，分段原值分别为越西五里河段10.20km和"
        "越西河河东大桥至瓦岩沟汇口段14.09km。两段合计24.29km，与总量口径相差1.01km，"
        "该差异在本次工作中保留并如实披露，不据此自行调整任一分段数值，后续以澄清为准。"
    )
    issues = consistency_rules.detect_unmarked_conflicts([("s1b2", text)], results)
    assert issues == []


def test_conflict_not_disclosed_is_blocker():
    results = consistency_rules.check_numeric_consistency(_scale_facts())
    text = "新建堤防总长25.30km，两段分别为10.20km和14.09km。"
    issues = consistency_rules.detect_unmarked_conflicts([("b1", text)], results)
    assert len(issues) == 1
    assert issues[0]["code"] == "CONFLICT_VALUE_UNMARKED"


def test_conflict_described_as_rounding_is_blocker():
    results = consistency_rules.check_numeric_consistency(_scale_facts())
    text = (
        "新建堤防总长25.30km，两段分别为10.20km和14.09km，合计24.29km，"
        "与总量相差1.01km，该差异系舍入所致。"
    )
    issues = consistency_rules.detect_unmarked_conflicts([("b1", text)], results)
    assert len(issues) == 1
    assert "舍入" in issues[0]["message"]


def test_conflict_annotation_for_another_metric_does_not_count():
    results = consistency_rules.check_numeric_consistency(_scale_facts())
    text = (
        "新建堤防总长25.30km，两段分别为10.20km和14.09km。"
        "治理河长14.07km与分段合计14.065km相差0.005km，属可能舍入，以澄清为准。"
    )
    issues = consistency_rules.detect_unmarked_conflicts([("b1", text)], results)
    assert len(issues) == 1
    assert issues[0]["detail"]["metric"] == "embankment_length"


def test_conflict_disclosure_in_far_paragraph_does_not_cover_pair_block():
    results = consistency_rules.check_numeric_consistency(_scale_facts())
    blocks = [
        ("b1", "新建堤防总长25.30km，两段分别为10.20km和14.09km。"),
        ("b2", "施工组织按分段流水安排。"),
        ("b3", "分段合计10.20km加14.09km为24.29km，与总量相差1.01km，以澄清为准。"),
    ]
    issues = consistency_rules.detect_unmarked_conflicts(blocks, results)
    assert [item["block_id"] for item in issues] == ["b1"]


def test_apply_results_keeps_both_values_and_sources():
    rows = _scale_facts()
    results = consistency_rules.check_numeric_consistency(rows)
    total = rows[0]
    total["conditions"] = dict(total["conditions"])
    # apply 只对 ORM 对象生效，这里用轻量对象验证行为
    class Row:
        pass

    orm_like = []
    for item in rows:
        row = Row()
        row.id = UUID(item["id"])
        row.key = item["key"]
        row.object_label = item["object_label"]
        row.value = item["value"]
        row.unit = item["unit"]
        row.conditions = dict(item["conditions"])
        row.status = item["status"]
        orm_like.append(row)
    payload = [
        {
            **item,
            "total": {**item["total"], "fact_id": str(orm_like[0].id)},
            "components": [
                {**comp, "fact_id": str(orm_like[i + 1].id)}
                for i, comp in enumerate(item["components"])
            ],
        }
        for item in results
    ]
    changed = consistency_rules.apply_results_to_facts(orm_like, payload)
    assert str(orm_like[0].id) in changed
    assert orm_like[0].status == "conflict"
    assert orm_like[0].value == "25.30"
    assert orm_like[0].conditions["conflicts"]
    assert len(orm_like[0].conditions["consistency"]["component_fact_ids"]) == 2


# ---------------------------------------------------------------------------
# C 服务范围锁定
# ---------------------------------------------------------------------------


def _scope_facts(**overrides):
    values = [
        ("service_stage_scope", "服务阶段", "实施阶段的勘察设计", None, {}),
        ("service_duration", "服务期限", "30", "日历天", {}),
    ]
    return _facts(values)


def test_scope_inflation_blocker():
    issues = scope_lock.detect_scope_inflation(
        [{"id": "b1", "type": "paragraph", "text": "本项目包含初步设计和施工图设计阶段。"}],
        _scope_facts(),
        project_stage="实施阶段",
    )
    assert len(issues) == 1
    assert issues[0]["code"] == "SCOPE_INFLATION"
    assert "初步设计" in issues[0]["detail"]["out_of_scope"]


def test_scope_inside_purchased_stage_not_flagged():
    facts = _facts(
        [
            ("service_stage_scope", "服务阶段", "实施阶段的勘察设计", None, {}),
            ("service_duration", "服务期限", "30", "日历天", {}),
        ]
    )
    # scope 明确含“初步设计”时，正文写初步设计不算越界
    facts[0]["value"] = "初步设计阶段的勘察设计"
    issues = scope_lock.detect_scope_inflation(
        [{"id": "b1", "type": "paragraph", "text": "开展初步设计阶段的勘察工作。"}],
        facts,
        project_stage="初步设计",
    )
    assert issues == []


def test_scope_exclusion_phrase_not_flagged():
    issues = scope_lock.detect_scope_inflation(
        [{"id": "b1", "type": "paragraph", "text": "本项目不含初步设计，仅做实施阶段勘察设计。"}],
        _scope_facts(),
        project_stage="实施阶段",
    )
    assert issues == []


def test_blueprint_scope_key_points_scrubbed():
    blueprint = {
        "chapters": [
            {
                "order": 1,
                "title": "方案",
                "role": "开展实施阶段工作",
                "key_points": ["完成初步设计", "开展工程测量", "编制施工图预算"],
                "bridge_to_next": "衔接下一章",
            }
        ]
    }
    warnings = scope_lock.scrub_blueprint_scope(blueprint, _scope_facts(), project_stage="实施阶段")
    assert blueprint["chapters"][0]["key_points"] == ["开展工程测量"]
    assert len(warnings) == 2
    issues = scope_lock.blueprint_scope_issues(blueprint, _scope_facts(), project_stage="实施阶段")
    assert issues == []


def test_scope_prompt_locks_stage_and_duration():
    text = scope_lock.prompt_section(_scope_facts(), "实施阶段")
    assert "实施阶段的勘察设计" in text
    assert "30 日历天" in text
    assert "不得添加" in text


# ---------------------------------------------------------------------------
# D 引用真实性
# ---------------------------------------------------------------------------


def _normalize_claims(raw, block_text="本项目治理河长6.065km，新建堤防10.20km。"):
    issues = []
    blocks = [{"id": "b1", "type": "paragraph", "text": block_text}]
    claims = cg._normalize_claims(raw, blocks, {"s1"}, set(), issues)
    return claims, issues


def test_paraphrase_with_quotes_rejected():
    claims, issues = _normalize_claims(
        [
            {
                "block_id": "b1",
                "quote": "“本项目治理长度较大”",
                "quote_type": "paraphrase",
                "claim_type": "normative_requirement",
                "source_ids": ["s1"],
            }
        ]
    )
    assert claims == []
    assert any(issue["code"] == "CLAIM_PARAPHRASE_QUOTED" for issue in issues)


def test_verbatim_not_exact_rejected():
    claims, issues = _normalize_claims(
        [
            {
                "block_id": "b1",
                "quote": "本项目治理河长为6.065公里",
                "quote_type": "verbatim",
                "claim_type": "project_fact",
                "source_ids": ["s1"],
            }
        ]
    )
    assert claims == []
    assert any(issue["code"] == "CLAIM_QUOTE_MISMATCH" for issue in issues)


def test_verbatim_quote_must_exist_in_cited_source():
    issues = []
    blocks = [{"id": "b1", "type": "paragraph", "text": "本项目治理河长6.065km。"}]
    claims = cg._normalize_claims(
        [
            {
                "block_id": "b1",
                "quote": "本项目治理河长6.065km",
                "quote_type": "verbatim",
                "claim_type": "normative_requirement",
                "source_ids": ["s1"],
            }
        ],
        blocks,
        {"s1"},
        set(),
        issues,
        source_texts={"s1": "招标文件只写了新建堤防25.30km"},
    )
    # 不逐字出现在来源原文 → 不能作为 verbatim 展示；降级为 paraphrase 并保留 issue
    assert len(claims) == 1
    assert claims[0]["quote_type"] == "paraphrase"
    assert any(issue["code"] == "CLAIM_VERBATIM_DOWNGRADED" for issue in issues)


def test_verbatim_quote_in_cited_source_kept():
    issues = []
    blocks = [{"id": "b1", "type": "paragraph", "text": "本项目治理河长6.065km。"}]
    claims = cg._normalize_claims(
        [
            {
                "block_id": "b1",
                "quote": "本项目治理河长6.065km",
                "quote_type": "verbatim",
                "claim_type": "normative_requirement",
                "source_ids": ["s1"],
            }
        ],
        blocks,
        {"s1"},
        set(),
        issues,
        source_texts={"s1": "本项目治理河长6.065km，新建堤防10.20km。"},
    )
    assert len(claims) == 1
    assert claims[0]["quote_type"] == "verbatim"


def test_paraphrase_with_source_kept():
    claims, issues = _normalize_claims(
        [
            {
                "block_id": "b1",
                "quote": "本项目治理长度约六公里",
                "quote_type": "paraphrase",
                "claim_type": "normative_requirement",
                "source_ids": ["s1"],
            }
        ]
    )
    assert len(claims) == 1
    assert claims[0]["quote_type"] == "paraphrase"
    assert not any(issue["code"] == "CLAIM_PARAPHRASE_QUOTED" for issue in issues)


# ---------------------------------------------------------------------------
# E 问题单状态机 / 病句 / 导出快照
# ---------------------------------------------------------------------------


def test_placeholder_cleanup_keeps_sentence_complete():
    cleaned = cg._clean_replacement_text("按招标文件载明的服务期限按招标文件载明。")
    assert cleaned == "按招标文件载明的服务期限。"
    cleaned2 = cg._clean_replacement_text("服务期限【待核实】日。")
    assert cleaned2 == "服务期限按招标文件载明。"
    assert "的的" not in cg._clean_replacement_text("本项目区的的工程。")


def test_sentence_anomaly_detects_repeated_ngram_and_stacked_de():
    blocks = [
        {
            "id": "b1",
            "type": "paragraph",
            "text": "按招标文件载明的服务期限按招标文件载明。本项目区的的工程应按规范实施。",
        }
    ]
    anomalies = style_lint.detect_sentence_anomalies(blocks)
    types = {item["type"] for item in anomalies}
    assert "repeated_ngram" in types
    assert "stacked_de" in types


def test_rewrite_anomalous_sentence_marks_verified():
    blocks = [
        {
            "id": "b1",
            "type": "paragraph",
            "text": "按招标文件载明的服务期限按招标文件载明。",
        }
    ]
    anomalies = style_lint.detect_sentence_anomalies(blocks)
    stub = StubLLM(
        [
            {
                "rewrites": [
                    {
                        "block_id": "b1",
                        "original": "按招标文件载明的服务期限按招标文件载明。",
                        "rewritten": "服务期限按招标文件载明。",
                    }
                ]
            }
        ]
    )
    issues = []
    warnings = []
    applied = cg._rewrite_anomalous_sentences(stub, blocks, anomalies, set(), issues, warnings)
    assert applied == 1
    assert blocks[0]["text"] == "服务期限按招标文件载明。"
    assert issues[0]["status"] == "verified"


def test_executed_wording_only_after_applied():
    suggested = issue_state.make_issue(
        "NUMERIC_BLOCK_UNSOURCED", "blocker", "数值已移除；请补充依据。", status="suggested"
    )
    issue_state.enforce_message_status(suggested)
    assert "已移除" not in suggested["message"]
    applied = issue_state.make_issue(
        "NUMERIC_BLOCK_UNSOURCED", "blocker", "数值已移除；请补充依据。", status="applied"
    )
    issue_state.enforce_message_status(applied)
    assert "已移除" in applied["message"]


def test_snapshot_mismatch_detected():
    current = {"revisions": [{"chapter_id": "c1", "revision": 2}], "issues_hash": "abc"}
    ok, _ = issue_state.snapshot_matches({"revision_ids": {"c1": 2}, "issues_hash": "abc"}, current)
    assert ok
    bad, reason = issue_state.snapshot_matches({"revision_ids": {"c1": 1}}, current)
    assert not bad and "版本" in reason
    bad2, reason2 = issue_state.snapshot_matches({"issues_hash": "old"}, current)
    assert not bad2 and "问题单" in reason2


def _create_export_fixture(project, claims, quote_type="verbatim"):
    db = SessionLocal()
    try:
        chapter = Chapter(
            tenant_id=TENANT_DEMO,
            project_id=UUID(project),
            title="第一章 工程概况",
            level=1,
            order_no=1,
            objective="说明工程概况",
            requirement_revision_ids=[],
            target_length=1800,
            status="draft",
        )
        db.add(chapter)
        db.flush()
        revision = ChapterRevision(
            tenant_id=TENANT_DEMO,
            chapter_id=chapter.id,
            revision=1,
            content_json={
                "blocks": [
                    {"id": "b1", "type": "paragraph", "text": "工程治理河长按招标文件载明。"}
                ],
                "claims": claims,
                "requirement_responses": [],
            },
            input_snapshot={},
            model="stub",
            prompt_version="test",
            status="draft",
            source_state="has_sources",
            issues=[
                {
                    "code": "TEST_ISSUE",
                    "severity": "minor",
                    "status": "applied",
                    "message": "测试问题已执行",
                }
            ],
            open_questions=[],
        )
        db.add(revision)
        db.commit()
        db.refresh(revision)
        return str(chapter.id), str(revision.id)
    finally:
        db.close()


def _create_source(project_db, project_id):
    db = SessionLocal()
    try:
        doc = Document(
            tenant_id=TENANT_DEMO,
            project_id=UUID(project_id),
            role="tender",
            title="招标文件",
            classification="local_only",
        )
        db.add(doc)
        db.flush()
        version = DocumentVersion(
            tenant_id=TENANT_DEMO,
            document_id=doc.id,
            revision=1,
            original_filename="tender.pdf",
            object_key="k",
            sha256=uuid4().hex,
            size_bytes=100,
            mime="application/pdf",
        )
        db.add(version)
        db.flush()
        block = SourceBlock(
            tenant_id=TENANT_DEMO,
            parse_run_id=None,
            document_version_id=version.id,
            page_no=10,
            block_type="page",
            text="新建堤防14.09km",
            content_sha256=uuid4().hex,
        )
        # parse_run_id 外键不允许 None，这里用最小 parse run 不方便；改为直接用已有块的替代：
        db.rollback()
        return None
    finally:
        db.close()


def test_export_appendix_groups_verbatim_and_paraphrase(as_alice, project):
    block_id = str(uuid4())
    _create_export_fixture(
        project,
        [
            {
                "id": "c1",
                "block_id": "b1",
                "quote": "新建堤防14.09km",
                "quote_type": "verbatim",
                "claim_type": "project_fact",
                "source_ids": [block_id],
                "fact_refs": [],
            },
            {
                "id": "c2",
                "block_id": "b1",
                "quote": "堤防长度约十四公里",
                "quote_type": "paraphrase",
                "claim_type": "normative_requirement",
                "source_ids": [block_id],
                "fact_refs": [],
            },
        ],
    )
    response = as_alice.post(f"/api/v1/projects/{project}/exports", json={"mode": "review_draft"})
    assert response.status_code == 201, response.text
    payload = response.json()
    db = SessionLocal()
    try:
        job = db.query(ExportJob).filter(ExportJob.id == UUID(payload["id"])).first()
        path = docx_export.resolve_export_file(job)
    finally:
        db.close()
    from docx import Document as DocxDocument

    docx = DocxDocument(str(path))
    text = "\n".join(paragraph.text for paragraph in docx.paragraphs)
    assert "一、原文摘录（逐字，可回查页码）" in text
    assert "二、作者概括（非逐字原文，已指出来源页）" in text
    assert "作者概括——堤防长度约十四公里" in text
    assert payload["snapshot"]["chapter_count"] == 1


def test_export_snapshot_mismatch_returns_422(as_alice, project):
    _create_export_fixture(project, [])
    first = as_alice.post(f"/api/v1/projects/{project}/exports", json={"mode": "review_draft"})
    assert first.status_code == 201, first.text
    snapshot = first.json()["snapshot"]
    # 新增一个正文版本，旧快照必须被拒绝
    db = SessionLocal()
    try:
        chapter = db.query(Chapter).filter(Chapter.project_id == UUID(project)).first()
        db.add(
            ChapterRevision(
                tenant_id=TENANT_DEMO,
                chapter_id=chapter.id,
                revision=2,
                content_json={"blocks": [{"id": "b1", "type": "paragraph", "text": "更新后的正文。"}], "claims": []},
                input_snapshot={},
                model="stub",
                prompt_version="test",
                status="draft",
                source_state="none",
                issues=[],
                open_questions=[],
            )
        )
        db.commit()
    finally:
        db.close()
    stale = as_alice.post(
        f"/api/v1/projects/{project}/exports",
        json={"mode": "review_draft", "snapshot": snapshot},
    )
    assert stale.status_code == 422, stale.text
    assert stale.json()["code"] == "EXPORT_SNAPSHOT_MISMATCH"


# ---------------------------------------------------------------------------
# F 覆盖分母 / 越界实体
# ---------------------------------------------------------------------------


def test_zero_denominator_is_not_reported_as_pass(as_alice, project):
    db = SessionLocal()
    try:
        coverage = outline_plan.compute_coverage(
            db, UUID(project), chapters=[], structure={}
        )
    finally:
        db.close()
    assert coverage["technical_total"] == 0
    assert coverage["technical_available"] is False
    assert coverage["technical_coverage_note"]
    structure = coverage["tender_structure"]
    assert structure["scoring_available"] is False
    assert structure["format_available"] is False
    assert structure["structure_recognized"] is False


def test_foreign_entity_zone_and_place_detected():
    whitelist = {
        "project_name": "甲县防洪治理工程",
        "tender_norm": "甲县防洪治理工程治理河长",
        "foreign_names": {"乙县旧项目"},
        "place_tokens": {"乙县"},
        "zone_tokens": set(),
    }
    hits = foreign_entity.detect_entities("参考乙县旧项目，位于Ⅲ区。", whitelist)
    entities = {hit["entity"] for hit in hits}
    assert "乙县旧项目" in entities
    assert "乙县" in entities
    assert "Ⅲ区" in entities


def test_foreign_entity_body_block_is_blocker():
    whitelist = {
        "project_name": "甲县防洪治理工程",
        "tender_norm": "甲县防洪治理工程",
        "foreign_names": {"乙县旧项目"},
        "place_tokens": {"乙县"},
        "zone_tokens": set(),
    }
    issues = foreign_entity.detect_foreign_entities(
        [{"id": "b1", "type": "paragraph", "text": "参照乙县旧项目Ⅲ区经验。"}],
        whitelist,
    )
    assert len(issues) == 1
    assert issues[0]["code"] == "FOREIGN_ENTITY"
    assert issues[0]["severity"] == "blocker"


def test_foreign_entity_whitelist_built_from_other_projects(as_alice, project):
    other = as_alice.post(
        "/api/v1/projects",
        json={
            "name": "乙县旧防洪项目",
            "engineering_type": "river",
            "service_stage": "初步设计",
        },
    )
    assert other.status_code == 201, other.text
    db = SessionLocal()
    try:
        current = db.query(Project).filter(Project.id == UUID(project)).first()
        whitelist = foreign_entity.build_whitelist(db, current, tender_text="甲县防洪治理工程")
    finally:
        db.close()
    hits = foreign_entity.detect_entities("参考乙县旧防洪项目经验。", whitelist)
    assert any(hit["type"] in ("other_project", "place") for hit in hits)
