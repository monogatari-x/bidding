"""D37 回归（GPT D33-D36 复核退回项）：R2 指标定义/别名、R3 旧稿沿用安全化、
R4 审阅附录状态语义、P2 claim id 唯一性。

全部为纯函数/流程单元测试，不访问数据库、网络或模型。
"""
from types import SimpleNamespace

from app.services import chapter_generation as cg
from app.services import docx_export as de
from app.services import regional_indicators as ri


# ---------------------------------------------------------------------------
# R2：指标定义拆分、同义写法覆盖、未识别诊断
# ---------------------------------------------------------------------------


def _blocks(*pairs):
    return [SimpleNamespace(id=block_id, text=text, page_no=1) for block_id, text in pairs]


def _card(text, block_id="b1"):
    return ri.build_indicator_card(
        _blocks((block_id, text)), {block_id: "授权参考：某工程概况"}, [], {}
    )


def _group(card, indicator):
    return next((g for g in card["groups"] if g["indicator"] == indicator), None)


def test_r2_water_synonyms_map_to_same_indicator():
    cases = {
        "可供开发水电资源约70万千瓦。": ("水能可开发量", "70"),
        "全县水电可开发量为17.93万千瓦。": ("水能可开发量", "17.93"),
        "水电理论蕴藏量64.16万千瓦。": ("水能理论蕴藏量", "64.16"),
        "水力资源理论蕴藏量为9.07万千瓦。": ("水能理论蕴藏量", "9.07"),
    }
    for text, (label, value) in cases.items():
        group = _group(_card(text), label)
        assert group is not None, text
        assert group["selected"]["value"] == value, text


def test_r2_water_template_does_not_capture_other_resource_types():
    # 同样的“可供开发…资源”句式，但单位/资源类型不是水电 → 不得记成水能指标。
    card = _card("全县可供开发耕地资源70万亩。")
    assert _group(card, "水能可开发量") is None
    assert not any(g["indicator"].startswith("水能") for g in card["groups"])


def test_r2_same_water_indicator_conflicting_values_are_detected():
    blocks = [
        {"id": "p1", "type": "paragraph", "text": "可供开发水电资源约70万千瓦。"},
        {"id": "p2", "type": "paragraph", "text": "全县水能可开发量为17.93万千瓦。"},
    ]
    issues = ri.detect_inconsistent_values(blocks)
    target = [i for i in issues if i.get("detail", {}).get("indicator") == "水能可开发量"]
    assert len(target) == 1
    assert set(target[0]["detail"]["values"]) == {"70", "17.93"}
    assert {o["block_id"] for o in target[0]["detail"]["occurrences"]} == {"p1", "p2"}


def test_r2_population_definitions_are_not_merged():
    card = _card("2024年户籍人口40万人，常住人口30万人。")
    household = _group(card, "户籍人口")
    resident = _group(card, "常住人口")
    assert household and household["selected"]["value"] == "40"
    assert resident and resident["selected"]["value"] == "30"
    assert _group(card, "总人口") is None  # 不得并成同一“总人口”互相择值
    assert "户籍人口：选定 40" in card["prompt_section"]
    assert "常住人口：选定 30" in card["prompt_section"]

    blocks = [
        {"id": "p1", "type": "paragraph", "text": "2024年全县户籍人口40万人。"},
        {"id": "p2", "type": "paragraph", "text": "2024年全县常住人口30万人。"},
    ]
    assert ri.detect_inconsistent_values(blocks) == []


def test_r2_fiscal_definitions_are_not_merged():
    card = _card("2024年一般公共预算收入30亿元，财政总收入35亿元。")
    budget = _group(card, "一般公共预算收入")
    total = _group(card, "财政总收入")
    assert budget and budget["selected"]["value"] == "30"
    assert total and total["selected"]["value"] == "35"

    blocks = [
        {"id": "p1", "type": "paragraph", "text": "2024年全县一般公共预算收入30亿元。"},
        {"id": "p2", "type": "paragraph", "text": "2024年全县财政总收入35亿元。"},
    ]
    assert ri.detect_inconsistent_values(blocks) == []


def test_r2_actual_intro_and_precise_power_values_are_not_silently_clean():
    # GPT rev35 实例：同一县情源里“约70万千瓦”介绍值与“可开发量17.93万千瓦”
    # 精确值并存。指标卡不得只留一侧；待定时 detect 也不得用空结果宣告无冲突。
    blocks = [
        {"id": "s1b5", "type": "paragraph",
         "text": "境内水资源蕴藏量大，可供开发水电资源约70万千瓦。"},
        {"id": "s1b35", "type": "paragraph",
         "text": "全县水能理论蕴藏量64.16万千瓦，可开发量17.93万千瓦。"},
    ]
    public = [{"id": "p1", "title": "某县县情简介", "org": "某县政府", "stat_year": "2016"}]
    card = ri.build_indicator_card(
        [SimpleNamespace(id=b["id"], text=b["text"], page_no=1) for b in blocks],
        {b["id"]: "公开检索：某县政府·某县县情简介" for b in blocks},
        public,
        {b["id"]: "public:p1" for b in blocks},
    )
    developed = _group(card, "水能可开发量")
    assert developed is not None
    assert {c["value"] for c in developed["candidates"]} == {"70", "17.93"}
    assert developed["status"] == "pending"  # 同源同/缺年份，不自行择一
    assert "水能可开发量：待定" in card["prompt_section"]

    issues = ri.detect_inconsistent_values(
        blocks, current_values=ri.selected_value_map(card["groups"])
    )
    assert any(
        i["detail"]["indicator"] == "水能可开发量"
        and set(i["detail"]["values"]) == {"70", "17.93"}
        for i in issues
    )


def test_r2_unrecognized_candidates_are_diagnostics_only():
    # 尚未覆盖的同义写法：不得猜成某个指标进入正文/提示词，只进诊断供人工补别名。
    card = _card("全县水能资源可供开发量约70万千瓦。")
    assert card["groups"] == []
    diagnostics = card["diagnostics"]["unrecognized_candidates"]
    assert len(diagnostics) == 1
    assert diagnostics[0]["block_id"] == "b1"
    assert diagnostics[0]["value"] == "70"
    assert diagnostics[0]["unit"] == "万千瓦"
    assert "水能" in diagnostics[0]["keywords"]
    assert not card["prompt_section"]  # 诊断不得污染提示词


def test_r2_pre_selection_and_repair_use_same_definitions():
    card = _card("2024年户籍人口40万人，常住人口30万人；一般公共预算收入30亿元，财政总收入35亿元。")
    directives = ri.repair_directives(card["groups"])
    assert [d["indicator"] for d in directives] == [g["indicator"] for g in card["groups"]]
    assert {d["indicator"] for d in directives} == {
        "户籍人口", "常住人口", "一般公共预算收入", "财政总收入"
    }
    selected = ri.selected_value_map(card["groups"])
    assert ("户籍人口", "万人", None) in selected
    assert ("常住人口", "万人", None) in selected


# ---------------------------------------------------------------------------
# R3：旧稿沿用安全化（五种负向条件 + 固定位置映射 + 凭证保留）
# ---------------------------------------------------------------------------

HEADING = {"id": "h", "type": "heading", "text": "工程概况"}


class _FakeDB:
    def __init__(self, rows):
        self.rows = rows

    def query(self, *_):
        return self

    def filter(self, *_):
        return self

    def order_by(self, *_):
        return self

    def all(self):
        return self.rows


def _prior(blocks, claims=(), *, revision=1, needs_recheck=False):
    return SimpleNamespace(
        id=f"rev-{revision}",
        revision=revision,
        needs_recheck=needs_recheck,
        content_json={"blocks": list(blocks), "claims": list(claims)},
    )


def _failed(block_id="new", block_type="paragraph"):
    if block_type == "table":
        return {"id": block_id, "type": "table", "rows": [[cg.REGEN_REQUIRED_TEXT]]}
    return {"id": block_id, "type": "paragraph", "text": cg.REGEN_REQUIRED_TEXT}


def _recover(rows, blocks, claims=(), *, facts=(), evidence=(), allowed=None, extra=None):
    issues, questions, warnings = [], [], []
    claims = claims if isinstance(claims, list) else list(claims)
    count = cg._recover_failed_blocks(
        _FakeDB(rows),
        SimpleNamespace(id="chapter"),
        blocks,
        claims,
        [],
        issues,
        questions,
        warnings,
        facts=list(facts),
        evidence_blocks=list(evidence),
        allowed_numbers=allowed,
        extra_source_numbers=extra,
        consistency_numbers_by_fact=None,
    )
    return count, issues, questions, warnings


def _issue(issues, code):
    return next(issue for issue in issues if issue["code"] == code)


def test_r3_needs_recheck_prior_revision_is_not_reused():
    prior = _prior([HEADING, {"id": "old", "type": "paragraph", "text": "工程河段已建护岸。"}],
                   [{"id": "c1", "block_id": "old", "source_ids": ["s1"], "fact_refs": []}],
                   needs_recheck=True)
    blocks = [HEADING, _failed()]
    count, issues, questions, _ = _recover([prior], blocks, allowed=set(),
                                           evidence=[SimpleNamespace(id="s1", text="")])
    assert count == 1
    assert [block["id"] for block in blocks] == ["h"]  # 失败块被移除，未用旧稿填充
    assert not any(i["code"] == "GENERATION_FALLBACK_TO_PRIOR" for i in issues)
    removed = _issue(issues, "GENERATION_FAILED_BLOCK_REMOVED")
    assert removed["severity"] == "blocker"
    assert removed["status"] == "applied"
    assert questions[0]["category"] == "generation_failed"


def test_r3_retired_source_prevents_fallback():
    prior = _prior(
        [HEADING, {"id": "old", "type": "paragraph", "text": "工程河段已建护岸。"}],
        [{"id": "c1", "block_id": "old", "source_ids": ["retired-source"], "fact_refs": []}],
    )
    blocks = [HEADING, _failed()]
    count, issues, _, _ = _recover(
        [prior], blocks, allowed=set(), evidence=[SimpleNamespace(id="s1", text="")]
    )
    assert count == 1
    removed = _issue(issues, "GENERATION_FAILED_BLOCK_REMOVED")
    assert any(
        reason["reason"] == "source_or_fact_not_in_current_whitelist"
        for reason in removed["detail"]["fallback_rejected"]
    )
    assert [block["id"] for block in blocks] == ["h"]


def test_r3_retired_fact_prevents_fallback():
    prior = _prior(
        [HEADING, {"id": "old", "type": "paragraph", "text": "工程河段已建护岸。"}],
        [{"id": "c1", "block_id": "old", "source_ids": [], "fact_refs": ["retired-fact"]}],
    )
    blocks = [HEADING, _failed()]
    _, issues, _, _ = _recover([prior], blocks, allowed=set(), facts=[])
    removed = _issue(issues, "GENERATION_FAILED_BLOCK_REMOVED")
    assert any(
        reason["reason"] == "source_or_fact_not_in_current_whitelist"
        for reason in removed["detail"]["fallback_rejected"]
    )


def test_r3_type_mismatch_prevents_fallback():
    prior = _prior([HEADING, {"id": "old", "type": "paragraph", "text": "原第一段是区域背景。"}])
    blocks = [HEADING, _failed("new-first", block_type="table")]
    _, issues, _, _ = _recover([prior], blocks, allowed=set())
    removed = _issue(issues, "GENERATION_FAILED_BLOCK_REMOVED")
    assert any(
        reason["reason"] == "type_mismatch"
        for reason in removed["detail"]["fallback_rejected"]
    )


def test_r3_numbers_not_supported_by_current_check_prevent_fallback():
    prior = _prior([HEADING, {"id": "old", "type": "paragraph", "text": "旧范围为999km。"}])
    blocks = [HEADING, _failed()]
    _, issues, _, _ = _recover([prior], blocks, allowed={"100"})
    removed = _issue(issues, "GENERATION_FAILED_BLOCK_REMOVED")
    assert any(
        reason["reason"] == "numbers_not_supported_by_current_check"
        for reason in removed["detail"]["fallback_rejected"]
    )
    assert [block["id"] for block in blocks] == ["h"]


def test_r3_fallback_without_current_check_context_is_refused():
    # 无 allowed_numbers / 事实 / 来源上下文时无从复核 → 不沿用（GPT 探针 1）。
    prior = _prior(
        [HEADING, {"id": "old", "type": "paragraph", "text": "旧范围为999km。"}],
        [{"id": "old-claim", "block_id": "old",
          "source_ids": ["retired-source"], "fact_refs": ["retired-fact"]}],
        needs_recheck=True,
    )
    blocks = [HEADING, _failed()]
    count, issues, _, _ = _recover([prior], blocks)
    assert count == 1
    assert [block["id"] for block in blocks] == ["h"]
    assert not any(i["code"] == "GENERATION_FALLBACK_TO_PRIOR" for i in issues)


def test_r3_position_mapping_is_fixed_before_removals():
    # GPT 探针 2：失败表先被移除时，后面的失败段不得前移去拿旧稿第 1 段。
    prior = _prior([
        HEADING,
        {"id": "old-area", "type": "paragraph", "text": "原第一段是区域背景。"},
        {"id": "old-scale", "type": "table", "rows": [["原第二块是工程规模表。"]]},
    ])
    blocks = [HEADING, _failed("new-first", block_type="table"), _failed("new-second")]
    count, issues, _, _ = _recover([prior], blocks, allowed=set())
    assert count == 2
    assert all(block["id"] == "h" for block in blocks)  # 两个失败块都被移除，不串位沿用
    assert all("原第一段是区域背景" not in cg._block_search_text(b) for b in blocks)
    removed = [i for i in issues if i["code"] == "GENERATION_FAILED_BLOCK_REMOVED"]
    assert {i["detail"]["ordinal"] for i in removed} == {1, 2}
    assert all(
        any(reason["reason"] == "type_mismatch" for reason in i["detail"]["fallback_rejected"])
        for i in removed
    )


def test_r3_valid_fallback_keeps_provenance_and_review_flag():
    prior = _prior([
        HEADING,
        {"id": "old", "type": "paragraph", "text": "工程河段现状有已建护岸，局部岸坡冲刷。"},
    ], [{"id": "old-claim", "block_id": "old", "source_ids": ["s1"], "fact_refs": []}])
    blocks = [HEADING, _failed()]
    claims = [{"id": "new-claim", "block_id": "new", "source_ids": ["s1"], "fact_refs": []}]
    count, issues, _, warnings = _recover(
        [prior], blocks, claims, allowed=set(),
        evidence=[SimpleNamespace(id="s1", text="工程河段现状有已建护岸，局部岸坡冲刷。")],
    )
    assert count == 1
    assert blocks[1]["text"] == "工程河段现状有已建护岸，局部岸坡冲刷。"
    assert [claim["id"] for claim in claims] == ["old-claim@1"]
    assert claims[0]["block_id"] == "new"
    fallback = _issue(issues, "GENERATION_FALLBACK_TO_PRIOR")
    assert fallback["status"] == "applied"
    assert fallback["detail"]["source_revision"] == 1
    assert fallback["detail"]["source_block_id"] == "old"
    assert fallback["detail"]["review_required"] is True
    assert warnings and "须复核" in warnings[0]


def test_r3_removal_records_blocker_and_open_question():
    blocks = [HEADING, _failed()]
    _, issues, questions, _ = _recover([], blocks, allowed=set())
    removed = _issue(issues, "GENERATION_FAILED_BLOCK_REMOVED")
    assert removed["severity"] == "blocker"
    assert removed["detail"]["ordinal"] == 1
    assert removed["detail"]["section"] == "工程概况"
    assert questions and questions[0]["block_id"] == "new"


# ---------------------------------------------------------------------------
# R4：审阅附录状态语义
# ---------------------------------------------------------------------------


def test_r4_disposition_strings_reflect_real_state():
    assert de._issue_disposition({"status": "applied"}) == "已执行修改，待复核"
    assert de._issue_disposition({"status": "verified"}) == "复核通过"
    assert de._issue_disposition(
        {"code": "GENERATION_FAILED_BLOCK_REMOVED", "status": "applied"}
    ) == "已移除，待补足"
    assert de._issue_disposition(
        {"code": "GENERATION_FALLBACK_TO_PRIOR", "status": "applied",
         "detail": {"source_revision": 2}}
    ) == "已沿用第2版旧稿，待复核"
    assert de._issue_disposition({"status": "found"}) == ""
    assert de._issue_disposition({"status": "suggested"}) == ""


def test_r4_professional_instruction_hidden_business_summary_visible():
    issue = {
        "code": "PROFESSIONAL_REVIEW",
        "severity": "blocker",
        "status": "applied",
        "block_id": "b9",
        "message": "删除段末工程联系句，保留事实描述。",
        "summary": "专业审读提出的正文问题（块 b9），已执行定向修改，独立专业复核尚未完成",
    }
    assert de._is_internal_issue(issue)
    visible = de._issue_visible_text(issue)
    assert "删除段末工程联系句" not in visible
    assert "专业审读提出的正文问题（块 b9）" in visible
    assert de._issue_disposition(issue) == "已执行修改，待复核"

    no_summary = dict(issue, summary="")
    visible = de._issue_visible_text(no_summary)
    assert "删除段末工程联系句" not in visible
    assert "（块 b9）" in visible


# ---------------------------------------------------------------------------
# P2：claim id 唯一性
# ---------------------------------------------------------------------------


def test_p2_duplicate_claim_ids_are_deterministically_renumbered():
    claims = [
        {"id": "c1", "block_id": "b1"},
        {"id": "c1", "block_id": "b2"},
        {"id": "c1", "block_id": "b3"},
        {"id": "c2", "block_id": "b4"},
    ]
    issues = []
    changed = cg._ensure_unique_claim_ids(claims, issues)
    assert changed == 2
    assert [claim["id"] for claim in claims] == ["c1", "c1__dup2", "c1__dup3", "c2"]
    issue = _issue(issues, "CLAIM_ID_DUPLICATED")
    assert issue["status"] == "applied"
    assert issue["severity"] == "major"
    assert len(issue["detail"]["duplicates"]) == 2
    assert issue["detail"]["duplicates"][0]["original_id"] == "c1"
    assert issue["detail"]["duplicates"][0]["new_id"] == "c1__dup2"


def test_p2_unique_claim_ids_are_untouched_and_raise_no_issue():
    claims = [{"id": "c1", "block_id": "b1"}, {"id": "c2", "block_id": "b2"}]
    issues = []
    assert cg._ensure_unique_claim_ids(claims, issues) == 0
    assert [claim["id"] for claim in claims] == ["c1", "c2"]
    assert issues == []


def test_p2_missing_claim_ids_get_unique_ids():
    claims = [{"block_id": "b1"}, {"block_id": "b2"}]
    issues = []
    assert cg._ensure_unique_claim_ids(claims, issues) == 0
    assert [claim["id"] for claim in claims] == ["claim-0", "claim-1"]
    assert issues == []
