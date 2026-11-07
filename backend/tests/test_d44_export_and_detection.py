"""D44：导出修缮（Part A）与生成侧检测补强（Part B）的回归测试。

Part A（docx_export）：
- A1 章节分页改用“段前分页”，不再新增只含分页符的空段落（D43 p187 整页空白）；
- A2 “本章待确认事项”去重、按块号稳定排序、真实缺项置顶、内部代码中文化、左对齐；
- A3 附录引用编号唯一（同一来源多条引文共用一个 [n] 号，正文角标可对应）；
- A4 公开资料摘录剥离网页导航文字；
- A5 封面标段名回退为中性中文、引用定位语模板化。

Part B（检测）：
- B1 必要性节复述指标卡经济值 → major；
- B2 中文叙述残留非白名单英文 token → minor；
- B3 同指标多精度/多形态 → major/minor。

测试数据全部使用通用样例（无项目专名）。
"""
from types import SimpleNamespace

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt

from app.services import regional_indicators as ri
from app.services import style_lint
from app.services.docx_export import (
    MODE_REVIEW_DRAFT,
    _add_section_title,
    _glue_latin_tokens,
    _lot_label,
    _page_location,
    _render_appendix,
    _render_chapter,
    _render_public_sources_appendix,
    _strip_web_boilerplate,
)
from app.services.docx_template import DEFAULT_TEMPLATE_PATH

ZW = "﻿"


def _doc():
    return Document(str(DEFAULT_TEMPLATE_PATH))


def _clean(text: str) -> str:
    return text.replace(ZW, "")


def _chapter(issues=None, questions=None, blocks=None):
    return SimpleNamespace(
        id="c1",
        title="测试章",
        level=1,
        content_json={
            "blocks": blocks or [{"id": "b1", "type": "paragraph", "text": "正文段落。"}],
            "claims": [],
        },
        open_questions=questions or [],
        issues=issues or [],
    )


def _render(issues=None, questions=None, blocks=None):
    doc = _doc()
    _render_chapter(doc, _chapter(issues, questions, blocks), "1", _chapter(issues, questions, blocks),
                    MODE_REVIEW_DRAFT, {})
    return [p for p in doc.paragraphs]


def _pending_lines(paragraphs):
    """取“本章待确认事项”标题之后的条目行。"""
    lines = []
    started = False
    for paragraph in paragraphs:
        text = _clean(paragraph.text)
        if text.strip() == "本章待确认事项":
            started = True
            continue
        if started and text.strip():
            lines.append(text)
    return lines


# ---------------------------------------------------------------------------
# A1：分页
# ---------------------------------------------------------------------------


def test_section_title_uses_page_break_before_without_empty_paragraph():
    doc = _doc()
    before = len(doc.paragraphs)
    _add_section_title(doc, "附录：引用来源（审阅草稿）")
    paragraphs = doc.paragraphs
    assert len(paragraphs) == before + 1
    added = paragraphs[-1]
    assert added.text == "附录：引用来源（审阅草稿）"
    assert added.style.name == "Section Title"
    assert added.paragraph_format.page_break_before is True
    # 没有“只含分页符”的空段落
    assert all(p.text.strip() for p in paragraphs[before:])


def test_document_requests_field_update_on_open():
    """视觉项 3-10：目录是 TOC 域，需让 Word 打开即更新，否则仍是占位文本。"""
    from docx.oxml.ns import qn
    from app.services.docx_export import _enable_field_update_on_open

    doc = _doc()
    _enable_field_update_on_open(doc)
    node = doc.settings.element.find(qn("w:updateFields"))
    assert node is not None
    assert node.get(qn("w:val")) == "true"
    # 幂等：重复调用不追加第二个节点
    _enable_field_update_on_open(doc)
    nodes = doc.settings.element.findall(qn("w:updateFields"))
    assert len(nodes) == 1


def test_pending_items_trailing_item_never_lands_alone_on_a_page():
    """视觉项 3-5 续：一级章另起页后，上一章清单末条可能独占一页（复验 p35）。

    末条必须与上一条同页（keep_with_next 从末尾两两成对），小节标题也不得
    单独留在页脚。
    """
    doc = _doc()
    issues = [
        {"code": "CLAIM_MISSING_FACT", "severity": "major", "block_id": f"s1b{i}",
         "message": f"问题{i}。"}
        for i in range(1, 6)
    ]
    revision = _chapter(issues=issues)
    _render_chapter(doc, revision, "1", revision, MODE_REVIEW_DRAFT, {})

    heading = next(p for p in doc.paragraphs if p.text.strip() == "本章待确认事项")
    assert heading.paragraph_format.keep_with_next is True

    items = [p for p in doc.paragraphs if p.text.strip().startswith(("1. ", "2. ", "3. ", "4. ", "5. "))]
    assert len(items) == 5
    # 从末尾两两成对：(4,5)、(2,3) 连排，末条因而不会独占一页
    assert items[-2].paragraph_format.keep_with_next is True
    assert items[1].paragraph_format.keep_with_next is True
    assert items[2].paragraph_format.keep_with_next is not True
    assert items[-1].paragraph_format.keep_with_next is not True
    assert items[0].paragraph_format.keep_with_next is not True


def test_level1_chapter_heading_starts_on_new_page():
    """视觉项 3-7：一级章另起页，用段前分页（不额外插空段落）。"""
    paragraphs = _render()
    heading = next(p for p in paragraphs if p.text.startswith("第1章"))
    assert heading.paragraph_format.page_break_before is True

    doc = _doc()
    sub = SimpleNamespace(
        id="c2", title="子节", level=2,
        content_json={"blocks": [{"id": "b1", "type": "paragraph", "text": "正文。"}], "claims": []},
        open_questions=[], issues=[],
    )
    _render_chapter(doc, sub, "1.1", sub, MODE_REVIEW_DRAFT, {})
    sub_heading = next(p for p in doc.paragraphs if p.text.startswith("1.1 "))
    assert not sub_heading.paragraph_format.page_break_before


# ---------------------------------------------------------------------------
# A2：待确认事项
# ---------------------------------------------------------------------------


def test_pending_items_deduplicate_identical_text():
    issues = [
        {"code": "STYLE_LIST_DUMP", "severity": "minor", "block_id": f"b{i}",
         "message": "正文段落呈清单式罗列（≥3 个名词短语以顿号/分号连接且无动词），应改写为叙述。"}
        for i in range(1, 21)
    ]
    lines = _pending_lines(_render(issues=issues))
    assert len(lines) == 1
    assert "清单式罗列" in lines[0]


def test_pending_items_sorted_by_block_number_naturally():
    issues = [
        {"code": "CLAIM_MISSING_FACT", "severity": "major", "block_id": "s1b16", "message": "问题十六。"},
        {"code": "CLAIM_MISSING_FACT", "severity": "major", "block_id": "s1b5", "message": "问题五。"},
        {"code": "CLAIM_MISSING_FACT", "severity": "major", "block_id": "s1b6", "message": "问题六。"},
    ]
    lines = _pending_lines(_render(issues=issues))
    order = [line.split("（校验问题")[0] for line in lines]
    assert order[0].endswith("问题五。")
    assert order[1].endswith("问题六。")
    assert order[2].endswith("问题十六。")


def test_pending_items_put_real_missing_facts_on_top():
    questions = [{"question": "缺少施工条件资料，需补充。", "category": "missing_fact", "block_id": "s2b3"}]
    issues = [
        {"code": "STYLE_LIST_DUMP", "severity": "minor", "block_id": "s1b1",
         "message": "正文段落呈清单式罗列，应改写为叙述。"},
    ]
    lines = _pending_lines(_render(issues=issues, questions=questions))
    assert "缺少施工条件资料" in lines[0]
    assert "清单式罗列" in lines[1]


def test_pending_items_hide_internal_codes_but_keep_problem_and_status():
    issues = [
        {
            "code": "PROFESSIONAL_REVIEW",
            "severity": "blocker",
            "status": "found",
            "block_id": "b1",
            "message": "专业审读发现正文与工作条件不一致，需复核。",
        },
        {
            "code": "FOREIGN_ENTITY",
            "severity": "major",
            "status": "suggested",
            "block_id": "b1",
            "message": "正文出现与本项目无关的外部项目名称。",
        },
    ]
    lines = _pending_lines(_render(issues=issues))
    joined = "\n".join(lines)
    # 内部标签不外泄
    for token in ("PROFESSIONAL_REVIEW", "FOREIGN_ENTITY", "blocker", "missing_fact", "major"):
        assert token not in joined
    # 问题本身与处理状态仍可见（PROFESSIONAL_REVIEW 只藏指令文本，保留块号与中性说明）
    assert "专业审读提出的正文问题（块 b1）" in joined
    assert "外部项目名称" in joined
    assert "阻断" in joined
    assert "建议修改（未执行）" in joined


def test_pending_items_stale_note_is_chinese_and_kept():
    """视觉项 3-3：旧稿整理标记不外泄，只留“需复核”这一状态（D37/R4 状态不藏）。"""
    questions = [{"question": "需确认运输条件。", "category": "missing_fact", "review_basis_stale": True}]
    joined = "\n".join(_pending_lines(_render(questions=questions)))
    assert "【修改前记录，需按新正文复核】" not in joined
    assert "修改前记录" not in joined  # 内部流程用语不外泄
    assert "待按新正文复核" in joined  # 但“需要复核”的状态必须可见


def test_pending_items_translate_internal_terms_into_chinese():
    issues = [
        {"code": "CLAIM_VERBATIM_DOWNGRADED", "severity": "major", "status": "applied", "block_id": "s1b3",
         "message": "verbatim claim 的 quote 未逐字出现在来源原文中，已降级为 paraphrase（作者概括，保留 source_ids）"},
        {"code": "CLAIM_ID_DUPLICATED", "severity": "major", "status": "applied", "block_id": "s1b4",
         "message": "4 条 claim 的 id 重复，已按出现顺序重编号（首条保留原 id）。"},
    ]
    joined = "\n".join(_pending_lines(_render(issues=issues)))
    for token in ("verbatim", "claim", "paraphrase", "source_ids", "id "):
        assert token not in joined
    assert "逐字引文的原文未逐字出现在来源原文中，已降级为作者概括" in joined
    assert "4 条引文的编号重复" in joined


def test_pending_items_every_question_shows_a_status_note():
    """D37/R4：问题与状态都要可见；分类未映射时不得静默丢状态。"""
    questions = [
        {"question": "新建堤防总长与分段合计存在差异，需澄清。", "category": "conflicting_fact"},
        {"question": "资料尚未取得，待补充。", "category": "missing_resource"},
        {"question": "分类词典里没有的类别。", "category": "brand_new_category"},
        {"question": "纯字符串问题（无分类字段）。"},
    ]
    lines = _pending_lines(_render(questions=questions))
    joined = "\n".join(lines)
    assert "（数据口径冲突）" in joined
    assert "（资料未获取）" in joined
    # 未收录分类与无分类问题统一给中性状态
    assert joined.count("（待确认）") >= 2
    assert "brand_new_category" not in joined


def test_pending_items_translate_remaining_internal_terms():
    """导出实测残留（D44 复验页 25/26/34）：citation / scope / normative_requirement。"""
    issues = [
        {"code": "CLAIM_MISSING_SOURCE", "severity": "major", "status": "found", "block_id": "s9b15",
         "message": "1 个 citation 不在本次输入白名单，已剔除"},
        {"code": "CLAIM_MISSING_SOURCE", "severity": "major", "status": "found", "block_id": "s9b2",
         "message": "normative_requirement 类引文缺少有效引用来源"},
        {"code": "SCOPE_OUT_OF_CONTRACT", "severity": "blocker", "status": "found", "block_id": "s4b8",
         "message": "本项目仅购买招标文件载明的服务阶段，请删除或改为 scope 内工作。"},
    ]
    joined = "\n".join(_pending_lines(_render(issues=issues)))
    for token in ("citation", "normative_requirement", "scope"):
        assert token not in joined
    assert "1 个引用不在本次输入白名单" in joined
    assert "规范性要求类引文缺少有效引用来源" in joined
    assert "请删除或改为范围内工作" in joined


def test_pending_items_are_left_aligned_and_long_latin_tokens_glued():
    questions = [{"question": "联网接口需按 GB/T 28181 与某厂商 ISAPI 规范对接。", "block_id": "s1b2"}]
    paragraphs = _render(questions=questions)
    entry = next(p for p in paragraphs if "ISAPI" in _clean(p.text))
    assert entry.alignment == WD_ALIGN_PARAGRAPH.LEFT
    assert entry.paragraph_format.first_line_indent == Pt(0)
    # “GB/T”这类带分隔符的标识内插粘合符，避免被拆到两行
    assert "GB/" + ZW + "T" in entry.text


# ---------------------------------------------------------------------------
# A3：附录编号唯一
# ---------------------------------------------------------------------------


def test_appendix_number_unique_when_source_has_multiple_quotes():
    doc = _doc()
    meta = {
        "s1": {
            "number": 14,
            "quote": "第一段引文。",
            "quote_type": "verbatim",
            "items": [
                {"quote": "第一段引文。", "quote_type": "verbatim"},
                {"quote": "第二段引文。", "quote_type": "verbatim"},
            ],
        }
    }
    source_index = {"s1": {"document_title": "某资料", "printed_page": 12}}
    _render_appendix(doc, ["s1"], meta, source_index)
    lines = [_clean(p.text) for p in doc.paragraphs if p.text.strip()]
    numbered = [line for line in lines if line.startswith("[14]")]
    assert len(numbered) == 2
    assert numbered[0].startswith("[14] 《某资料》第 12 页：")
    assert numbered[1].startswith("[14] 同源另段引文")
    # 全篇 [14] 只对应一个来源：不再出现第二个不同来源占用同一编号
    assert len([line for line in lines if line.startswith("[")]) == 2


def test_appendix_skips_sources_without_quote_of_that_type():
    doc = _doc()
    meta = {
        "s1": {"number": 1, "items": [{"quote": "逐字引文。", "quote_type": "verbatim"}]},
        "s2": {"number": 2, "items": [{"quote": "作者概括。", "quote_type": "paraphrase"}]},
    }
    source_index = {
        "s1": {"document_title": "甲资料", "printed_page": 3},
        "s2": {"document_title": "乙资料", "printed_page": 9},
    }
    _render_appendix(doc, ["s1", "s2"], meta, source_index)
    lines = [_clean(p.text) for p in doc.paragraphs if p.text.strip()]
    verbatim_block = lines[lines.index("一、原文摘录（逐字，可回查页码）"):lines.index("二、作者概括（非逐字原文，已指出来源页）")]
    assert any("[1]" in line for line in verbatim_block)
    assert not any("[2]" in line for line in verbatim_block)


# ---------------------------------------------------------------------------
# A4：网页导航文字
# ---------------------------------------------------------------------------


def test_web_boilerplate_stripped():
    raw = "字体：【大 中 小】打印本页\n某县位于某省东部，总面积 2256 平方公里。\n关闭窗口"
    cleaned = _strip_web_boilerplate(raw)
    assert "某县位于某省东部" in cleaned
    for noise in ("字体", "打印本页", "关闭窗口", "【大 中 小】"):
        assert noise not in cleaned


def test_web_boilerplate_keeps_plain_excerpt():
    raw = "据统计，全县耕地面积约 30 万亩。"
    assert _strip_web_boilerplate(raw) == raw


def test_public_sources_appendix_strips_navigation():
    chapter = SimpleNamespace(id="c1", title="工程概况", level=1)
    revision = SimpleNamespace(
        content_json={
            "blocks": [{"id": "b1", "type": "paragraph", "text": "正文。"}],
            "claims": [],
            "public_sources": [
                {
                    "id": "pub1",
                    "org": "某县统计局",
                    "title": "统计公报",
                    "url": "http://example.gov.cn/1",
                    "status": "candidate",
                    "stat_year": "2020",
                    "excerpt": "字体：【大 中 小】打印本页 全县生产总值 120 亿元。",
                }
            ],
        },
        open_questions=[],
        issues=[],
    )
    doc = _doc()
    _render_public_sources_appendix(doc, [(chapter, "1")], {chapter.id: revision})
    text = "\n".join(_clean(p.text) for p in doc.paragraphs)
    assert "全县生产总值 120 亿元" in text
    assert "打印本页" not in text
    assert "【大 中 小】" not in text


# ---------------------------------------------------------------------------
# A5：封面与引用定位语
# ---------------------------------------------------------------------------


def test_lot_label_falls_back_to_neutral_chinese():
    english_only = SimpleNamespace(name="Lot A river survey", code="LOT-A")
    label = _lot_label(english_only)
    assert not label.startswith("Lot")
    assert "标段" in label
    assert "待按招标文件补正" in label
    assert _lot_label(SimpleNamespace(name="第一标段", code="A")) == "第一标段"
    assert _lot_label(None) == "（未指定标段）"


def test_page_location_expands_machine_page_strings():
    assert _page_location({"document_title": "某资料", "printed_page": "tbl0005/p2690后"}) == (
        "《某资料》表格 0005（原文段落 2690 之后，非页码）"
    )
    assert _page_location({"document_title": "某资料", "printed_page": "虚拟页13"}) == (
        "《某资料》第 13 页（虚拟页码，非原文件页码）"
    )
    assert _page_location({"document_title": "某资料", "printed_page": "第 7 页"}) == "《某资料》第 7 页"
    assert _page_location({"document_title": "某资料", "page_no": 21}) == "《某资料》第 21 页"
    assert "页 页" not in _page_location({"document_title": "某资料", "printed_page": "tbl0004/p2601后"})


def test_glue_latin_tokens_prevents_break_within_identifier():
    assert _glue_latin_tokens("tbl0005/p2690后") == "tbl0005/" + ZW + "p2690后"
    # 中文之间不插入粘合符
    assert _glue_latin_tokens("第 5 页/共 20 页") == "第 5 页/共 20 页"
    # 小数点两侧都是数字时不插粘合符，保持数值原样可复制可检索
    assert _glue_latin_tokens("面积 2256.47 平方公里") == "面积 2256.47 平方公里"


# ---------------------------------------------------------------------------
# B1：必要性节复述经济数据
# ---------------------------------------------------------------------------


def _groups():
    return [
        {"indicator": "地区生产总值", "unit": "亿元", "status": "selected",
         "selected": {"value": "120.5", "year": "2020"}, "candidates": []},
        {"indicator": "粮食产量", "unit": "万吨", "status": "selected",
         "selected": {"value": "14.17", "year": "2020"}, "candidates": []},
        {"indicator": "城镇居民人均可支配收入", "unit": "元", "status": "selected",
         "selected": {"value": "38000", "year": "2020"}, "candidates": []},
    ]


def test_necessity_restatement_detected_when_values_repeated():
    blocks = [
        {"id": "s4b2", "type": "paragraph",
         "text": "建设必要性：地区生产总值 120.5 亿元，粮食产量 14.17 万吨，"
                 "城镇居民人均可支配收入 38000 元，资料齐备。"},
        {"id": "s4b5", "type": "paragraph",
         "text": "县域生产总值 120.5 亿元的规模说明灌溉需求存在。"},
    ]
    issues = ri.detect_necessity_restatement(blocks, _groups())
    assert issues and issues[0]["code"] == "REGIONAL_INDICATOR_NECESSITY_RESTATED"
    assert issues[0]["severity"] == "major"
    assert {o["block_id"] for o in issues[0]["detail"]["occurrences"]} == {"s4b2", "s4b5"}


def test_necessity_restatement_not_fired_for_single_reference_or_other_sections():
    single = [{"id": "s4b2", "type": "paragraph",
               "text": "建设必要性：县域生产总值 120.5 亿元，资料缺项影响方案编制。"}]
    assert ri.detect_necessity_restatement(single, _groups()) == []
    other_section = [{"id": "s2b2", "type": "paragraph",
                      "text": "地区生产总值 120.5 亿元，粮食产量 14.17 万吨，城镇居民人均可支配收入 38000 元。"}]
    assert ri.detect_necessity_restatement(other_section, _groups()) == []
    # 没有指标卡（groups=None）时不检测，避免无依据报错
    assert ri.detect_necessity_restatement(
        [{"id": "s4b2", "type": "paragraph", "text": "地区生产总值 120.5 亿元，粮食产量 14.17 万吨。"}], None
    ) == []


def test_necessity_restatement_reaches_repair_targets():
    blocks = [{"id": "s4b2", "type": "paragraph",
               "text": "建设必要性：地区生产总值 120.5 亿元，粮食产量 14.17 万吨，"
                       "城镇居民人均可支配收入 38000 元。"}]
    issues = ri.detect_inconsistent_values(blocks, current_values=None, groups=_groups())
    codes = {issue["code"] for issue in issues}
    assert "REGIONAL_INDICATOR_NECESSITY_RESTATED" in codes
    targets = {
        occurrence.get("block_id")
        for issue in issues
        for occurrence in (issue.get("detail") or {}).get("occurrences") or []
    }
    assert "s4b2" in targets


# ---------------------------------------------------------------------------
# B2：残留英文 token
# ---------------------------------------------------------------------------


def test_residual_latin_flags_word_inside_chinese_sentence():
    blocks = [{"id": "b1", "type": "paragraph",
               "text": "本工程参考 Hall 等人提出的方法进行布置。"}]
    issues = [i for i in style_lint.lint_blocks(blocks) if i["code"] == "STYLE_RESIDUAL_LATIN"]
    assert issues and issues[0]["severity"] == "minor"
    assert "Hall" in issues[0]["detail"]["tokens"]


def test_residual_latin_allows_whitelisted_units_and_abbreviations():
    blocks = [{"id": "b1", "type": "paragraph",
               "text": "灌区面积约 12 km²，设计流量 0.8 m³/s，采用 A2/O 工艺，"
                       "按 GB/T 50014 与 4A 级景区标准执行，年均气温 16℃。"}]
    issues = [i for i in style_lint.lint_blocks(blocks) if i["code"] == "STYLE_RESIDUAL_LATIN"]
    assert issues == []


def test_residual_latin_allows_road_codes_in_chinese_sentence():
    """B2 负向：国道/省道/县道编号是专名，正文里与中文混排不算残留外文。"""
    blocks = [{"id": "b1", "type": "paragraph",
               "text": "县域内 G245 县城过境段改线全力推进，S71 金西高速公路即将开工，"
                       "X001 县道与堤防并行段需同步协调。"}]
    issues = [i for i in style_lint.lint_blocks(blocks) if i["code"] == "STYLE_RESIDUAL_LATIN"]
    assert issues == []


def test_residual_latin_ignores_pure_english_sentences_and_urls():
    blocks = [
        {"id": "b1", "type": "paragraph", "text": "详见 https://example.gov.cn/hall/brief 页面。"},
        {"id": "b2", "type": "paragraph", "text": "Hall effect sensor specification sheet."},
    ]
    issues = [i for i in style_lint.lint_blocks(blocks) if i["code"] == "STYLE_RESIDUAL_LATIN"]
    assert issues == []


# ---------------------------------------------------------------------------
# B3：同指标多精度
# ---------------------------------------------------------------------------


def test_precision_variants_major_when_values_differ():
    blocks = [
        {"id": "s1b1", "type": "paragraph", "text": "全县苹果种植面积达 10 万亩。"},
        {"id": "s2b3", "type": "paragraph", "text": "苹果种植面积 53000 亩。"},
    ]
    issues = ri.detect_precision_variants(blocks)
    assert issues and issues[0]["code"] == "REGIONAL_INDICATOR_PRECISION"
    assert issues[0]["severity"] == "major"


def test_precision_variants_minor_when_difference_within_rounding():
    blocks = [
        {"id": "s1b1", "type": "paragraph", "text": "全县苹果种植面积达 6 万亩。"},
        {"id": "s2b3", "type": "paragraph", "text": "苹果种植面积 6.08 万亩。"},
    ]
    issues = ri.detect_precision_variants(blocks)
    assert issues and issues[0]["severity"] == "minor"


def test_precision_variants_ignores_distinct_objects_and_covered_units():
    distinct_objects = [
        {"id": "s1b1", "type": "paragraph", "text": "苹果面积 10 万亩。"},
        {"id": "s2b3", "type": "paragraph", "text": "烤烟面积 5 万亩。"},
    ]
    assert ri.detect_precision_variants(distinct_objects) == []
    # 平方公里等既有指标模式已覆盖的单位不重复报（由 detect_inconsistent_values 负责）
    covered = [
        {"id": "s1b1", "type": "paragraph", "text": "县域面积 2256.47 平方公里。"},
        {"id": "s2b3", "type": "paragraph", "text": "县域面积 2256.56 平方公里。"},
    ]
    assert ri.detect_precision_variants(covered) == []
