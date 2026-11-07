"""D36 回归：引用孤行根治（U+FEFF 粘连）与审阅草稿附录过滤/已处理标注。

- 引用孤行：正文末字符与上标引用之间必须紧贴 U+FEFF（ZERO WIDTH NO-BREAK
  SPACE）。D36 实测 Word 不尊重 U+2060 在 CJK→ASCII 括号边界的作用，仍会断行。
- 附录（D37/R4 更新语义）：PROFESSIONAL_REVIEW 的 message 是模型修复指令，
  不写入审阅草稿附录；但该业务问题、所在块与处理状态必须保留可见，不得整条
  隐藏（否则未解决问题数会被渲染层悄悄减少）。已处理项标注真实去向：
  applied→“已执行修改，待复核”、verified→“复核通过”、移除→“已移除，待补足”、
  沿用旧稿→“已沿用第 N 版旧稿，待复核”，且不改 issue 数据。
"""
import copy
from types import SimpleNamespace

from docx import Document

from app.services.docx_export import (
    MODE_REVIEW_DRAFT,
    _append_citation_marks,
    _is_internal_issue,
    _issue_disposition,
    _render_blocks,
    _render_chapter,
)
from app.services.docx_template import DEFAULT_TEMPLATE_PATH

ZW = "﻿"
WJ = "⁠"


def _doc():
    return Document(str(DEFAULT_TEMPLATE_PATH))


def _clean(text):
    return text.replace(WJ, "").replace(ZW, "")


# ---------------------------------------------------------------------------
# A：引用孤行
# ---------------------------------------------------------------------------


def test_citation_glue_is_zero_width_no_break_space_attached_to_body():
    doc = _doc()
    paragraph = doc.add_paragraph("工程河段防洪能力不足。")
    _append_citation_marks(paragraph, ["s1"], {"s1": {"number": 4}})

    body_run, cite_run, tail_run = paragraph.runs
    # U+FEFF 紧贴正文末字符（中间不能隔 WJ，否则 Word 仍可在边界断行）
    assert body_run.text == "工程河段防洪能力不足" + ZW
    assert not body_run.font.superscript
    # 引用标仍为上标，编号不变
    assert cite_run.font.superscript is True
    assert _clean(cite_run.text) == "[4]"
    # 句末标点仍在引用标之后，且非上标
    assert tail_run.text == "。"
    assert not tail_run.font.superscript
    assert paragraph.text == "工程河段防洪能力不足" + ZW + cite_run.text + "。"


def test_citation_numbers_sorted_and_deduplicated():
    doc = _doc()
    paragraph = doc.add_paragraph("现状描述。")
    meta = {"a": {"number": 3}, "b": {"number": 1}, "c": {"number": 2}}
    _append_citation_marks(paragraph, ["a", "b", "c", "b", "missing"], meta)
    cite = next(run for run in paragraph.runs if run.font.superscript)
    assert _clean(cite.text) == "[1,2,3]"


def test_citation_glue_added_when_no_terminal_punctuation():
    doc = _doc()
    paragraph = doc.add_paragraph("以“零关古道”屏障")
    _append_citation_marks(paragraph, ["s1"], {"s1": {"number": 7}})
    assert paragraph.runs[0].text.endswith("屏障" + ZW)
    assert paragraph.text.count(ZW) == 1


# ---------------------------------------------------------------------------
# B：附录过滤与已处理标注
# ---------------------------------------------------------------------------


def test_internal_issue_message_flagged_but_issue_itself_visible():
    # _is_internal_issue 语义收敛为“message 是内部指令”，不再表示“整条隐藏”
    assert _is_internal_issue({"code": "PROFESSIONAL_REVIEW"})
    assert _is_internal_issue({"code": " professional_review "})
    assert not _is_internal_issue({"code": "CLAIM_MISSING_FACT"})
    assert not _is_internal_issue({"message": "PROFESSIONAL_REVIEW"})
    assert not _is_internal_issue("PROFESSIONAL_REVIEW")


def test_issue_disposition_mapping():
    assert _issue_disposition({"status": "applied"}) == "已执行修改，待复核"
    assert _issue_disposition({"status": "verified"}) == "复核通过"
    assert (
        _issue_disposition({"code": "GENERATION_FAILED_BLOCK_REMOVED", "status": "blocker"})
        == "已移除，待补足"
    )
    assert (
        _issue_disposition(
            {"code": "GENERATION_FALLBACK_TO_PRIOR", "status": "applied",
             "detail": {"source_revision": 3}}
        )
        == "已沿用第3版旧稿，待复核"
    )
    assert (
        _issue_disposition(
            {"status": "found", "detail": {"superseded_by_fallback": True, "fallback_source_revision": 3}}
        )
        == "已沿用第3版旧稿，待复核"
    )
    assert (
        _issue_disposition({"status": "found", "detail": {"superseded_by_fallback": True}})
        == "已沿用旧稿，待复核"
    )
    assert _issue_disposition({"status": "found"}) == ""
    assert _issue_disposition({"status": "suggested"}) == ""


def _chapter_with_issues(issues, questions=None):
    revision = SimpleNamespace(
        content_json={
            "blocks": [{"id": "b1", "type": "paragraph", "text": "正文段落。"}],
            "claims": [],
        },
        open_questions=questions or [],
        issues=issues,
    )
    chapter = SimpleNamespace(id="c1", title="测试章", level=1)
    doc = _doc()
    _render_chapter(doc, chapter, "1", revision, MODE_REVIEW_DRAFT, {})
    return doc


def test_professional_instruction_hidden_but_business_issue_visible():
    issues = [
        {
            "code": "PROFESSIONAL_REVIEW",
            "severity": "blocker",
            "status": "applied",
            "block_id": "b1",
            "message": "删除段末工程联系句，保留事实描述。",
            "summary": "专业审读提出的正文问题（块 b1），已执行定向修改，独立专业复核尚未完成",
        },
        {
            "code": "CLAIM_MISSING_FACT",
            "severity": "major",
            "status": "found",
            "block_id": "b1",
            "message": "claim 缺少有效 fact_id。",
        },
    ]
    doc = _chapter_with_issues(issues, questions=[{"question": "待确认事项"}])
    text = "\n".join(p.text for p in doc.paragraphs)
    # 指令长文本绝不外泄
    assert "删除段末工程联系句" not in text
    # 业务问题本身、块号与状态仍可见
    assert "专业审读提出的正文问题（块 b1）" in text
    # D44/A2：内部代码改为中文短语，英文代码不外泄（问题本身与状态照旧可见）
    assert "PROFESSIONAL_REVIEW" not in text
    assert "专业审读" in text
    assert "已执行修改，待复核" in text
    # 校验器内部术语在渲染层中文化（D44/A2），问题本身照旧可见
    assert "引文缺少有效事实编号" in text
    assert "CLAIM_MISSING_FACT" not in text
    assert "fact_id" not in text
    assert "本章待确认事项" in text


def test_professional_issue_without_summary_falls_back_to_neutral_business_text():
    issues = [
        {
            "code": "PROFESSIONAL_REVIEW",
            "severity": "blocker",
            "status": "applied",
            "block_id": "b7",
            "message": "内部修复指令长文本",
        }
    ]
    text = "\n".join(p.text for p in _chapter_with_issues(issues).paragraphs)
    assert "内部修复指令长文本" not in text
    assert "专业审读提出的正文问题（块 b7）" in text


def test_unexecuted_professional_blocker_stays_visible():
    issues = [
        {
            "code": "PROFESSIONAL_REVIEW",
            "severity": "blocker",
            "status": "found",
            "block_id": "b1",
            "message": "数据冲突仍待复核（模型修复指令）",
        }
    ]
    text = "\n".join(p.text for p in _chapter_with_issues(issues).paragraphs)
    assert "模型修复指令" not in text
    assert "专业审读提出的正文问题（块 b1）" in text
    assert "已发现" in text  # 未执行的 blocker 不得因渲染过滤消失


def test_chapter_with_only_professional_issue_still_has_appendix():
    issues = [
        {
            "code": "PROFESSIONAL_REVIEW",
            "severity": "blocker",
            "status": "applied",
            "block_id": "b1",
            "message": "内部修复指令",
        }
    ]
    text = "\n".join(p.text for p in _chapter_with_issues(issues).paragraphs)
    assert "本章待确认事项" in text
    assert "专业审读提出的正文问题（块 b1）" in text


def test_appendix_marks_handled_issues_and_leaves_pending():
    issues = [
        {"code": "A_CODE", "severity": "major", "status": "applied", "message": "已修问题"},
        {"code": "B_CODE", "severity": "major", "status": "verified", "message": "已复核问题"},
        {"code": "C_CODE", "severity": "major", "status": "applied", "message": "旧稿沿用问题",
         "detail": {"superseded_by_fallback": True, "fallback_source_revision": 3}},
        {"code": "GENERATION_FAILED_BLOCK_REMOVED", "severity": "blocker", "status": "blocker",
         "message": "生成未通过，已移除"},
        {"code": "D_CODE", "severity": "minor", "status": "found", "message": "待处理问题"},
        {"code": "E_CODE", "severity": "minor", "status": "suggested", "message": "建议修改问题"},
    ]
    original = copy.deepcopy(issues)
    doc = _chapter_with_issues(issues)
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "已执行修改，待复核" in text
    assert "复核通过" in text
    assert "已沿用第3版旧稿，待复核" in text
    assert "已移除，待补足" in text
    assert "已发现" in text
    assert "建议修改（未执行）" in text
    # 只改渲染，不改 issue 数据
    assert issues == original


# ---------------------------------------------------------------------------
# 表格引用：不再落到表格下方单独一行
# ---------------------------------------------------------------------------


def _table_block(caption):
    block = {
        "id": "t1",
        "type": "table",
        "caption": caption,
        "headers": ["依据文件", "适用环节"],
        "rows": [["招标文件", "全过程控制"]],
    }
    claims = [{"block_id": "t1", "source_ids": ["s1"]}]
    return block, claims


def test_table_citation_merged_into_caption():
    doc = _doc()
    block, claims = _table_block("表1 测试对照表")
    _render_blocks(doc, [block], claims, {"s1": {"number": 5}})

    caption = next(p for p in doc.paragraphs if p.text.startswith("表1 测试对照表"))
    assert "表1 测试对照表" in caption.text
    sup = [r for r in caption.runs if r.font.superscript]
    assert sup and _clean(sup[0].text) == "[5]"
    assert caption.runs[0].text.endswith(ZW)
    # 不存在只含引用标的独立段落
    assert not any(_clean(p.text).strip() in ("[5]", "[5]。") for p in doc.paragraphs)


def test_table_without_caption_uses_labelled_source_note():
    doc = _doc()
    block, claims = _table_block("")
    _render_blocks(doc, [block], claims, {"s1": {"number": 5}})

    note = next(p for p in doc.paragraphs if p.text.startswith("资料来源："))
    assert note.runs[0].text == "资料来源：" + ZW
    sup = [r for r in note.runs if r.font.superscript]
    assert sup and _clean(sup[0].text) == "[5]"
    assert not any(_clean(p.text).strip() in ("[5]", "[5]。") for p in doc.paragraphs)
