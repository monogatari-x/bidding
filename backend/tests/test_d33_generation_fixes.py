"""D33 新增回归：区域指标选用卡（B1）、清洗失败路径（B2）、引用孤行修复（B3）。

B1 全部为纯函数/提示词单元测试；B2 的首次移除/再生成沿用/数值拦截在 test_d8 与
test_d16 的原有端到端用例中改写覆盖，这里补方法资产字段与块状态单元检查；
B3 直接检查 docx run 结构（无前导可断行空白）。
"""
import json
from types import SimpleNamespace

from docx import Document

from app.services import chapter_generation as cg
from app.services import consistency_rules
from app.services import regional_indicators as ri
from app.services.docx_export import _append_citation_marks


# ---------------------------------------------------------------------------
# B1 区域背景指标选用卡
# ---------------------------------------------------------------------------


def _blocks(*pairs):
    return [
        SimpleNamespace(id=block_id, text=text, page_no=1) for block_id, text in pairs
    ]


def test_indicator_card_prefers_newer_government_value_and_prompt_line():
    blocks = _blocks(
        ("b1", "至2010年底，某县土地总面积2256.56平方公里。"),
        ("b2", "2025年末，全县幅员面积2256.47平方公里。"),
    )
    titles = {
        "b1": "公开检索：某县人民政府·某县县情简介",
        "b2": "公开检索：某县人民政府·某县概况",
    }
    card = ri.build_indicator_card(blocks, titles, [], {})
    area = next(group for group in card["groups"] if group["indicator"] == "县域面积")
    assert area["status"] == "selected"
    assert area["selected"]["value"] == "2256.47"
    assert area["selected"]["year"] == "2025"
    prompt = card["prompt_section"]
    assert "县域面积：选定 2256.47 平方公里" in prompt
    assert "2256.56" in prompt  # 拒用值仅卡内登记供追溯
    assert "不写入正文" in prompt


def test_indicator_card_prefers_statistical_report_over_county_page_same_year():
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
    assert gdp["selected"]["source_id"] == "b1"


def test_indicator_card_marks_pending_and_never_chooses_on_tie():
    blocks = _blocks(
        ("b1", "2024年全县地区生产总值120.5亿元。"),
        ("b2", "2024年全县地区生产总值118.2亿元。"),
    )
    titles = {
        "b1": "公开检索：某县人民政府·某县概况",
        "b2": "公开检索：某县人民政府·某县县情简介",
    }
    card = ri.build_indicator_card(blocks, titles, [], {})
    gdp = next(group for group in card["groups"] if group["indicator"] == "地区生产总值")
    assert gdp["status"] == "pending"
    assert gdp["reason"] == "same_priority_same_year"
    assert gdp["selected"] is None
    assert "地区生产总值：待定" in card["prompt_section"]
    assert "选定 120.5" not in card["prompt_section"]
    assert "不得自行择一" in card["prompt_section"]


def test_indicator_card_does_not_touch_adopted_project_scale_conflict():
    """④：工程总分冲突仍走 adoption 既有路径，指标卡不介入、不自动择新。"""
    metric = consistency_rules.metric_key("project_scale", "堤防总长")
    facts = [
        SimpleNamespace(id="t", key="project_scale", object_label="堤防总长", value="25.30",
                        unit="km", conditions={"total": True}, status="confirmed", source_ids=[]),
        SimpleNamespace(id="c1", key="project_scale", object_label="第一段堤防", value="12.00",
                        unit="km", conditions={"segment": "1"}, status="confirmed", source_ids=[]),
        SimpleNamespace(id="c2", key="project_scale", object_label="第二段堤防", value="12.29",
                        unit="km", conditions={"segment": "2"}, status="confirmed", source_ids=[]),
        SimpleNamespace(
            id="adopt", key="numeric_basis_adoption", object_label="采用决定",
            value="按25.30控制", unit=None, status="confirmed", confirmation_id="conf-1",
            source_ids=["s1"],
            conditions={
                "valid_replay_as_of": "2026-01-14",
                "metric": metric,
                "total_fact_id": "t",
                "component_fact_ids": ["c1", "c2"],
                "adopted_total": "25.30",
            },
        ),
    ]
    results = consistency_rules.check_numeric_consistency(facts)
    assert results and results[0]["status"] == "conflict"
    adopted = consistency_rules.attach_adopted_bases(results, facts, as_of="2026-01-14")
    assert adopted[0].get("adopted_basis")

    blocks = _blocks(("b1", "新建堤防25.30km，第一段12.00km，第二段12.29km。"))
    card = ri.build_indicator_card(blocks, {"b1": "测试招标文件7.pdf"}, [], {})
    # 指标卡只处理区域背景类文档，不把工程规模当作区域指标
    assert card["groups"] == []
    assert card["prompt_section"] is None
    # 已有采用决定不受指标卡影响（纯函数、无副作用）
    again = consistency_rules.attach_adopted_bases(results, facts, as_of="2026-01-14")
    assert again[0].get("adopted_basis")


def test_indicator_card_prompt_reaches_chapter_prompt():
    blocks = _blocks(
        ("b1", "至2010年底，某县土地总面积2256.56平方公里。"),
        ("b2", "2025年末，全县幅员面积2256.47平方公里。"),
    )
    titles = {
        "b1": "公开检索：某县人民政府·某县县情简介",
        "b2": "公开检索：某县人民政府·某县概况",
    }
    card = ri.build_indicator_card(blocks, titles, [], {})
    project = SimpleNamespace(name="测试项目", engineering_type="river", service_stage="初步设计")
    chapter = SimpleNamespace(
        title="工程概况", objective="写清区域与工程事实", target_length=1800, section_key="overview"
    )
    _, prompt = cg._build_chapter_prompt(
        project, chapter, [], [], blocks, titles, indicator_section=card["prompt_section"]
    )
    assert ri.PROMPT_TITLE in prompt
    assert "县域面积：选定 2256.47 平方公里" in prompt


def test_post_check_detects_mixed_values_and_exempts_distinct_years():
    """⑤ 正文混用两值 → 命中；⑥ 变动指标+各自标明原年 → 不误报。"""
    mixed = [
        {"id": "p1", "type": "paragraph", "text": "县域面积2256.47平方公里。"},
        {"id": "p2", "type": "paragraph", "text": "全县幅员面积2256.56平方公里。"},
    ]
    issues = ri.detect_inconsistent_values(mixed)
    assert issues and issues[0]["code"] == "REGIONAL_INDICATOR_INCONSISTENT"
    assert issues[0]["severity"] == "major"
    assert set(issues[0]["detail"]["values"]) == {"2256.47", "2256.56"}

    by_year = [
        {"id": "p1", "type": "paragraph", "text": "2010年县域面积2256.56平方公里。"},
        {"id": "p2", "type": "paragraph", "text": "2024年县域面积2256.47平方公里。"},
    ]
    assert ri.detect_inconsistent_values(by_year) == []

    # 同一年度内仍有两个值 → 不豁免
    same_year = [
        {"id": "p1", "type": "paragraph", "text": "2024年县域面积2256.56平方公里。"},
        {"id": "p2", "type": "paragraph", "text": "2024年县域面积2256.47平方公里。"},
    ]
    assert ri.detect_inconsistent_values(same_year)


# ---------------------------------------------------------------------------
# B2 清洗失败路径：方法资产字段参与失败块判定
# ---------------------------------------------------------------------------


def test_finalize_marks_equation_fields_as_failed_block():
    blocks = [
        {
            "id": "e1",
            "type": "equation",
            "caption": "公式【待核实】",
            "applicability": "适用【待核实】",
            "nodes": [],
        }
    ]
    cg._finalize_placeholders(blocks)
    assert cg.REGEN_REQUIRED_TEXT in cg._block_search_text(blocks[0])
    assert cg._is_failed_block(blocks[0])


def test_heading_is_not_treated_as_removable_failed_block():
    blocks = [{"id": "h1", "type": "heading", "level": 2, "text": "标题【待核实】"}]
    cg._finalize_placeholders(blocks)
    assert blocks[0]["type"] == "heading"  # 标题保留，不进入 B2 移除列表
    assert "h1" not in cg._section_position_index(blocks)


# ---------------------------------------------------------------------------
# B3 引用角标不得单独成行
# ---------------------------------------------------------------------------


def test_citation_run_has_no_breakable_whitespace():
    doc = Document()
    paragraph = doc.add_paragraph("工程河段现状防洪能力不足，沿岸耕地受淹。")
    _append_citation_marks(
        paragraph, ["s1", "s2"], {"s1": {"number": 1}, "s2": {"number": 2}}
    )
    run = next(item for item in paragraph.runs if item.font.superscript)
    assert run.font.superscript is True
    # 不得含 NBSP/普通空格/制表符/换行等可断行空白
    assert " " not in run.text
    assert not any(ch.isspace() for ch in run.text)
    # 仍用 word joiner 粘住编号，编号逻辑不变
    assert run.text.startswith("⁠")
    assert "[1,2]" in run.text.replace("⁠", "")
    # D33：引用标在句末标点之前，句号移到引用标之后。
    # D36：正文末字符与引用标之间用 U+FEFF 零宽不断行符粘连（WJ 在 CJK→ASCII
    # 括号边界不被 Word 尊重，实测仍断行）。
    assert paragraph.text == "工程河段现状防洪能力不足，沿岸耕地受淹﻿" + run.text + "。"
    assert paragraph.runs[0].text.endswith("﻿")
    assert paragraph.runs[-1].text == "。"
    assert not paragraph.runs[-1].font.superscript
