"""D34 回归：指标卡对象维度/同源规则（A1/A2）、输入范围（A3）、安全网豁免（A4）、
修复循环定向指令（B1）、claim 分类提示（B2）、旧稿沿用后的 issue 语义（B3）。

全部为纯函数/提示词/流程单元测试，不访问真实 LLM。
"""
import json
from types import SimpleNamespace

from app.services import chapter_generation as cg
from app.services import chapter_repair
from app.services import regional_indicators as ri


def _blocks(*pairs):
    return [SimpleNamespace(id=block_id, text=text, page_no=1) for block_id, text in pairs]


# ---------------------------------------------------------------------------
# A1 对象维度：不同河流同名指标不并组、不互相择值
# ---------------------------------------------------------------------------


RIVERS = (
    "全县水能蕴藏量64.16万千瓦，可开发量17.93万千瓦。甲河、乙河、丙河是县内水能资源主要河流，"
    "其中甲河水能理论蕴藏量为9.07万千瓦，可开发量3.624万千瓦；"
    "乙河水能理论蕴藏量为23.314万千瓦，可开发量5.026万千瓦；"
    "丙河水能理论蕴藏量为23.123万千瓦，可开发量8.291万千瓦。"
)


def test_indicator_card_splits_same_metric_by_river_object():
    card = ri.build_indicator_card(
        _blocks(("b1", RIVERS)), {"b1": "授权参考：某工程概况"}, [], {}
    )
    groups = card["groups"]
    developed = {g["object"]: g for g in groups if g["indicator"] == "水能可开发量"}
    theoretical = {g["object"]: g for g in groups if g["indicator"] == "水能理论蕴藏量"}
    assert {"甲河", "乙河", "丙河"} <= set(developed)
    assert {"甲河", "乙河", "丙河"} <= set(theoretical)
    # 每条河的每组只有一个值 → 各自选定，不跨对象并组
    for group in groups:
        if group["object"] in ("甲河", "乙河", "丙河"):
            assert group["status"] == "selected"
            assert group["reason"] == "only_value"
    assert developed["甲河"]["selected"]["value"] == "3.624"
    assert developed["乙河"]["selected"]["value"] == "5.026"
    assert developed["丙河"]["selected"]["value"] == "8.291"
    # 无对象的全县值单独成组，不与河流组混用
    assert developed[None]["selected"]["value"] == "17.93"
    assert "对象：甲河" in card["prompt_section"]
    assert "不得合并为县域总量" in card["prompt_section"]


def test_detector_does_not_flag_values_of_different_rivers():
    blocks = [
        {"id": "p1", "type": "paragraph", "text": "乙河水能理论蕴藏量为23.314万千瓦。"},
        {"id": "p2", "type": "paragraph", "text": "丙河水能理论蕴藏量为23.123万千瓦。"},
    ]
    assert ri.detect_inconsistent_values(blocks) == []


# ---------------------------------------------------------------------------
# A2 同源多值规则
# ---------------------------------------------------------------------------


def test_same_source_values_with_distinct_years_stay_by_year():
    blocks = _blocks(
        ("b1", "至2010年底，某县土地总面积2256.56平方公里；2025年末，某县幅员面积2256.47平方公里。")
    )
    card = ri.build_indicator_card(blocks, {"b1": "授权参考：某工程概况"}, [], {})
    area = next(group for group in card["groups"] if group["indicator"] == "县域面积")
    assert area["status"] == "by_year"
    assert area["reason"] == "same_source_distinct_years"
    assert area["selected"] is None  # 不选定单值
    assert [row["value"] for row in area["by_year"]] == ["2256.56", "2256.47"]
    prompt = card["prompt_section"]
    assert "按年度并存" in prompt
    assert "2010年 2256.56" in prompt and "2025年 2256.47" in prompt
    assert "引用旧值必须在数值前直接标明原年" in prompt


def test_same_source_same_year_values_are_pending():
    blocks = _blocks(
        ("b1", "2024年全县地区生产总值120.5亿元；2024年全县地区生产总值118.2亿元。")
    )
    card = ri.build_indicator_card(blocks, {"b1": "授权参考：某工程概况"}, [], {})
    gdp = next(group for group in card["groups"] if group["indicator"] == "地区生产总值")
    assert gdp["status"] == "pending"
    assert gdp["reason"] == "same_source_same_or_missing_year"
    assert gdp["selected"] is None
    assert "地区生产总值：待定" in card["prompt_section"]
    assert "不得自行择一" in card["prompt_section"]


def test_cross_source_selection_unchanged_from_d33():
    blocks = _blocks(
        ("b1", "2024年全县地区生产总值120.5亿元。"),
        ("b2", "2024年全县地区生产总值118.2亿元。"),
    )
    titles = {
        "b1": "公开检索：某县统计局·2024年国民经济和社会发展统计公报",
        "b2": "公开检索：某县人民政府·某县县情简介",
    }
    card = ri.build_indicator_card(blocks, titles, [], {})
    gdp = next(group for group in card["groups"] if group["indicator"] == "地区生产总值")
    assert gdp["status"] == "selected"
    assert gdp["reason"] == "statistical_report_preferred"
    assert gdp["selected"]["value"] == "120.5"


# ---------------------------------------------------------------------------
# A3 输入范围：并列结构里的第一项指标仍能进卡
# ---------------------------------------------------------------------------


def test_enumerated_food_output_is_extracted_with_first_item():
    text = "粮食及肉类总产量分别达到14.17万吨、2．34万吨。"
    found = [item for item in ri._extract(text, fallback_year="2024") if item["label"] == "粮食产量"]
    assert [item["value_text"] for item in found] == ["14.17"]
    assert found[0]["year"] == "2024"


def test_enumerated_rule_does_not_guess_other_items_or_areas():
    # 只有肉类产量：不得记成粮食产量
    assert not any(
        item["label"] == "粮食产量"
        for item in ri._extract("全县肉类总产量2.34万吨。")
    )
    # 粮食播种面积不是粮食产量（单位不同，也不该被并列规则吃进来）
    assert not any(
        item["label"] == "粮食产量"
        for item in ri._extract("粮食播种面积47.75万亩。")
    )


def test_public_bulletin_food_value_enters_card():
    block = _blocks(("b1", "特色小畜禽出栏53.24万只，粮食及肉类总产量分别达到14.17万吨、2．34万吨。"))
    card = ri.build_indicator_card(
        block,
        {"b1": "公开检索：某县统计局·2024年国民经济和社会发展统计公报"},
        [{"id": "p1", "title": "某县2024年国民经济和社会发展统计公报", "org": "某县统计局",
          "stat_year": "2024"}],
        {"b1": "public:p1"},
    )
    food = next(group for group in card["groups"] if group["indicator"] == "粮食产量")
    assert [candidate["value"] for candidate in food["candidates"]] == ["14.17"]
    assert food["selected"]["year"] == "2024"


# ---------------------------------------------------------------------------
# A4 安全网豁免：未标年处只允许当前值，其余值须带年份
# ---------------------------------------------------------------------------


def test_detector_exempts_current_value_without_year_and_old_value_with_year():
    blocks = [
        {"id": "p1", "type": "paragraph", "text": "全县幅员面积2256.47平方公里。"},
        {"id": "p2", "type": "paragraph", "text": "2010年全县土地总面积2256.56平方公里。"},
    ]
    assert ri.detect_inconsistent_values(blocks) == []


def test_detector_reports_two_unmarked_values():
    blocks = [
        {"id": "p1", "type": "paragraph", "text": "全县幅员面积2256.47平方公里。"},
        {"id": "p2", "type": "paragraph", "text": "全县土地总面积2256.56平方公里。"},
    ]
    assert ri.detect_inconsistent_values(blocks)


def test_detector_reports_two_values_in_same_year():
    blocks = [
        {"id": "p1", "type": "paragraph", "text": "2024年全县幅员面积2256.47平方公里。"},
        {"id": "p2", "type": "paragraph", "text": "2024年全县土地总面积2256.56平方公里。"},
    ]
    assert ri.detect_inconsistent_values(blocks)


def test_detector_reports_old_value_occurring_without_year():
    blocks = [
        {"id": "p1", "type": "paragraph", "text": "全县幅员面积2256.47平方公里。"},
        {"id": "p2", "type": "paragraph", "text": "2010年全县土地总面积2256.56平方公里。"},
        {"id": "p3", "type": "paragraph", "text": "全县土地总面积2256.56平方公里。"},
    ]
    assert ri.detect_inconsistent_values(blocks)


# ---------------------------------------------------------------------------
# B1 混值块进入修复目标，修复后复跑不再命中
# ---------------------------------------------------------------------------


def test_indicator_mixed_block_is_repaired_with_explicit_directives(monkeypatch):
    blocks = [
        {"id": "b1", "type": "paragraph", "text": "2024年全县幅员面积2256.47平方公里。"},
        {"id": "b2", "type": "paragraph", "text": "2024年全县土地总面积2256.56平方公里。"},
    ]
    titles = {
        "b1": "公开检索：某县统计局·2024年国民经济和社会发展统计公报",
        "b2": "公开检索：某县人民政府·某县县情简介",
    }
    evidence = [
        SimpleNamespace(id="s1", text="2024年全县幅员面积2256.47平方公里。"),
        SimpleNamespace(id="s2", text="2010年全县土地总面积2256.56平方公里。"),
    ]
    claims = [
        {"block_id": "b1", "quote": "2024年全县幅员面积2256.47平方公里。",
         "quote_type": "paraphrase", "claim_type": "regional_background",
         "source_ids": ["s1"], "fact_refs": []},
        {"block_id": "b2", "quote": "2024年全县土地总面积2256.56平方公里。",
         "quote_type": "paraphrase", "claim_type": "regional_background",
         "source_ids": ["s2"], "fact_refs": []},
    ]
    # The selection ledger comes from source evidence, not the erroneous model body.
    card = ri.build_indicator_card(_blocks(("b1", evidence[0].text), ("b2", evidence[1].text)),
                                   titles, [], {})
    current = ri.selected_value_map(card["groups"])
    precheck = ri.detect_inconsistent_values(blocks, current_values=current)
    targets = sorted({
        occurrence["block_id"]
        for issue in precheck for occurrence in issue["detail"]["occurrences"]
    })
    assert targets == ["b1", "b2"]
    directives = ri.repair_directives(card["groups"])
    allowed = {cg._normalize_number(n) for n in cg._numbers_in("".join(s.text for s in evidence))}

    captured = {}

    def call(client, system, prompt, validate, **kwargs):
        captured["system"] = system
        captured["payload"] = json.loads(prompt)
        corrected = {
            "blocks": [
                {"id": "b1", "type": "paragraph", "text": "2024年全县幅员面积2256.47平方公里。"},
                {"id": "b2", "type": "paragraph", "text": "2010年全县土地总面积2256.56平方公里。"},
            ],
            "claims": [
                {"id": "c1", "block_id": "b1", "quote": "2024年全县幅员面积2256.47平方公里。",
                 "quote_type": "paraphrase", "claim_type": "regional_background",
                 "source_ids": ["s1"]},
                {"id": "c2", "block_id": "b2", "quote": "2010年全县土地总面积2256.56平方公里。",
                 "quote_type": "paraphrase", "claim_type": "regional_background",
                 "source_ids": ["s2"]},
            ],
        }
        validate(corrected)
        return corrected, {"input_tokens": 1, "output_tokens": 1, "retries": 0}

    monkeypatch.setattr(cg, "_call_json", call)
    result, _usage = chapter_repair.repair_overview(
        SimpleNamespace(), blocks, claims, [], evidence, allowed, {}, SimpleNamespace(sources=[], public_alias={}),
        titles, issue_targets=targets, indicator_directives=directives,
    )

    assert result["applied"] and set(result["block_ids"]) == {"b1", "b2"}
    assert "indicator_directives" in captured["payload"]
    assert "区域背景指标定向指令" in captured["system"]
    assert "同指标同对象只用indicator_directives给定的值" in captured["system"]
    # 修复后复跑检测：不再命中
    assert ri.detect_inconsistent_values(blocks, current_values=current) == []


# ---------------------------------------------------------------------------
# B2 claim 分类引导与拦截强度不变
# ---------------------------------------------------------------------------


def test_regional_data_mislabeled_project_fact_is_still_blocked():
    blocks = [{"id": "b1", "type": "paragraph", "text": "2024年全县地区生产总值120.5亿元。"}]
    issues = []
    cg._normalize_claims(
        [{"block_id": "b1", "quote": "2024年全县地区生产总值120.5亿元。",
          "quote_type": "verbatim", "claim_type": "project_fact",
          "source_ids": ["s1"], "fact_refs": []}],
        blocks, {"s1"}, set(), issues,
    )
    assert any(issue["code"] == "CLAIM_MISSING_FACT" for issue in issues)


def test_claim_protocol_prompt_names_regional_background_for_statistics():
    project = SimpleNamespace(name="测试项目", engineering_type="river", service_stage="初步设计")
    chapter = SimpleNamespace(title="工程概况", objective="写清区域事实", target_length=1800)
    system, _prompt = cg._build_chapter_prompt(
        project, chapter, [], [], [], {"s1": "公开检索：某县统计公报"}
    )
    assert "一律使用claim_type=regional_background" in system
    assert "不得误标为project_fact" in system


# ---------------------------------------------------------------------------
# B3 旧稿沿用后 issue 注记
# ---------------------------------------------------------------------------


def _fake_revision_db(content_json, revision=1):
    row = SimpleNamespace(
        id=f"rev-{revision}", revision=revision, content_json=content_json,
        needs_recheck=False,
    )

    class _Query:
        def filter(self, *args, **kwargs):
            return self

        def order_by(self, *args, **kwargs):
            return self

        def all(self):
            return [row]

    class _Db:
        def query(self, *args, **kwargs):
            return _Query()

    return _Db()


def test_fallback_marks_existing_block_issues_as_superseded():
    prior = {
        "blocks": [
            {"id": "h1", "type": "heading", "level": 2, "text": "工程区现状"},
            {"id": "old", "type": "paragraph", "text": "工程河段现状有已建护岸，局部岸坡冲刷。"},
        ],
        "claims": [
            {"id": "old-claim", "block_id": "old", "source_ids": ["s1"], "fact_refs": []},
        ],
    }
    evidence = [SimpleNamespace(id="s1", text="工程河段现状有已建护岸，局部岸坡冲刷。")]
    blocks = [
        {"id": "h1", "type": "heading", "level": 2, "text": "工程区现状"},
        {"id": "b2", "type": "paragraph", "text": cg.REGEN_REQUIRED_TEXT},
    ]
    issues = [{"code": "FABRICATED_NUMBER", "severity": "blocker", "block_id": "b2",
               "status": "found", "detail": {"numbers": ["99999"]}}]
    recovered = cg._recover_failed_blocks(
        _fake_revision_db(prior), SimpleNamespace(id="chapter"), blocks, [], [], issues, [], [],
        facts=[], evidence_blocks=evidence, allowed_numbers={"99999"},
        extra_source_numbers=None, consistency_numbers_by_fact=None,
    )
    assert recovered == 1
    fabricated = next(issue for issue in issues if issue["code"] == "FABRICATED_NUMBER")
    assert fabricated["status"] == "found"  # 不得伪标 verified
    assert fabricated["detail"]["superseded_by_fallback"] is True
    assert fabricated["detail"]["fallback_source_revision"] == 1
    assert "第1版" in fabricated["detail"]["status_note"]
    assert blocks[1]["text"].startswith("工程河段现状")
    fallback = next(issue for issue in issues if issue["code"] == "GENERATION_FALLBACK_TO_PRIOR")
    assert fallback["status"] == "applied"
