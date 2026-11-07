"""D10：院技术标模板（仅版式占位，不含任何真实项目内容）。

模板只提炼三份真实方案的版式特征：
- A4，左右 3.17cm、上下 2.54cm、页眉 1.5cm、页脚 1.8cm；
- 正文宋体 14pt、1.5 倍行距、首行缩进 2 字符、两端对齐；
- 标题 1/2/3 与表格、图注、页脚页码、目录 TOC 域、封面占位。

真实项目文字一律不写入模板：所有内容位均为 {{占位符}}。
生成脚本：backend/scripts/build_template.py（幂等，重复执行覆盖生成）。
"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

TEMPLATE_FILENAME = "院技术标模板.docx"
TEMPLATE_SUBJECT = "POC 技术标样式模板（仅版式占位，不含真实项目内容）"
BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_TEMPLATE_PATH = BACKEND_DIR / "templates" / TEMPLATE_FILENAME

_SONG = "宋体"
_HEI = "黑体"


def _set_style_font(style, *, name: str, size_pt: float, bold: bool = False) -> None:
    """同时设置西文与东亚字体，避免 Word 里中文回退成默认宋体以外的字体。"""
    style.font.name = name
    style.font.size = Pt(size_pt)
    style.font.bold = bold
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rfonts.set(qn(attr), name)


def add_field(paragraph, instruction: str, placeholder: str = "") -> None:
    """在段落中插入 Word 域（PAGE / TOC），Word 打开后按域指令更新。"""
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = f" {instruction} "
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    text = OxmlElement("w:t")
    text.text = placeholder
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for node in (begin, instr, separate, text, end):
        run._r.append(node)


def _enable_update_fields(doc: Document) -> None:
    """让 Word 打开文档时提示/自动更新 TOC 与页码。"""
    settings = doc.settings.element
    if settings.find(qn("w:updateFields")) is not None:
        return
    update = OxmlElement("w:updateFields")
    update.set(qn("w:val"), "true")
    settings.append(update)


def _style_alignment(style, alignment) -> None:
    style.paragraph_format.alignment = alignment


def _build_styles(doc: Document) -> None:
    styles = doc.styles

    normal = styles["Normal"]
    _set_style_font(normal, name=_SONG, size_pt=14)
    normal.paragraph_format.space_before = Pt(0)
    normal.paragraph_format.space_after = Pt(0)

    body = styles.add_style("Body", WD_STYLE_TYPE.PARAGRAPH)
    body.base_style = normal
    body.quick_style = True
    _set_style_font(body, name=_SONG, size_pt=14)
    _style_alignment(body, WD_ALIGN_PARAGRAPH.JUSTIFY)
    body.paragraph_format.line_spacing = 1.5
    body.paragraph_format.first_line_indent = Pt(28)  # 2 字符 × 14pt
    body.paragraph_format.space_before = Pt(0)
    body.paragraph_format.space_after = Pt(0)

    heading_specs = [
        ("Heading 1", 16, WD_ALIGN_PARAGRAPH.CENTER, 17.0, 16.5),
        ("Heading 2", 14, WD_ALIGN_PARAGRAPH.CENTER, 13.0, 13.0),
        ("Heading 3", 14, WD_ALIGN_PARAGRAPH.LEFT, 2.5, 2.5),
    ]
    for name, size, alignment, before, after in heading_specs:
        style = styles[name]
        _set_style_font(style, name=_HEI, size_pt=size, bold=True)
        _style_alignment(style, alignment)
        style.paragraph_format.space_before = Pt(before)
        style.paragraph_format.space_after = Pt(after)
        style.paragraph_format.line_spacing = 1.5
        style.paragraph_format.first_line_indent = Pt(0)
        style.paragraph_format.keep_with_next = True

    table_text = styles.add_style("Table Text", WD_STYLE_TYPE.PARAGRAPH)
    table_text.base_style = normal
    table_text.quick_style = True
    _set_style_font(table_text, name=_SONG, size_pt=10.5)
    _style_alignment(table_text, WD_ALIGN_PARAGRAPH.LEFT)
    table_text.paragraph_format.space_before = Pt(0)
    table_text.paragraph_format.space_after = Pt(0)
    table_text.paragraph_format.line_spacing = 1.0

    caption = styles.add_style("Figure Caption", WD_STYLE_TYPE.PARAGRAPH)
    caption.base_style = normal
    caption.quick_style = True
    _set_style_font(caption, name=_SONG, size_pt=10.5)
    _style_alignment(caption, WD_ALIGN_PARAGRAPH.CENTER)
    caption.paragraph_format.first_line_indent = Pt(0)
    caption.paragraph_format.space_before = Pt(3)
    caption.paragraph_format.space_after = Pt(3)

    section_title = styles.add_style("Section Title", WD_STYLE_TYPE.PARAGRAPH)
    section_title.base_style = normal
    section_title.quick_style = True
    _set_style_font(section_title, name=_HEI, size_pt=16, bold=True)
    _style_alignment(section_title, WD_ALIGN_PARAGRAPH.CENTER)
    section_title.paragraph_format.space_before = Pt(17)
    section_title.paragraph_format.space_after = Pt(16.5)
    section_title.paragraph_format.first_line_indent = Pt(0)

    cover_title = styles.add_style("Cover Title", WD_STYLE_TYPE.PARAGRAPH)
    cover_title.base_style = normal
    _set_style_font(cover_title, name=_HEI, size_pt=26, bold=True)
    _style_alignment(cover_title, WD_ALIGN_PARAGRAPH.CENTER)
    cover_title.paragraph_format.space_before = Pt(120)
    cover_title.paragraph_format.space_after = Pt(18)
    cover_title.paragraph_format.first_line_indent = Pt(0)

    cover_subtitle = styles.add_style("Cover Subtitle", WD_STYLE_TYPE.PARAGRAPH)
    cover_subtitle.base_style = normal
    _set_style_font(cover_subtitle, name=_HEI, size_pt=16, bold=True)
    _style_alignment(cover_subtitle, WD_ALIGN_PARAGRAPH.CENTER)
    cover_subtitle.paragraph_format.space_after = Pt(72)
    cover_subtitle.paragraph_format.first_line_indent = Pt(0)

    cover_meta = styles.add_style("Cover Meta", WD_STYLE_TYPE.PARAGRAPH)
    cover_meta.base_style = normal
    _set_style_font(cover_meta, name=_SONG, size_pt=14)
    _style_alignment(cover_meta, WD_ALIGN_PARAGRAPH.CENTER)
    cover_meta.paragraph_format.line_spacing = 1.5
    cover_meta.paragraph_format.first_line_indent = Pt(0)

    toc_title = styles.add_style("TOC Title", WD_STYLE_TYPE.PARAGRAPH)
    toc_title.base_style = normal
    _set_style_font(toc_title, name=_HEI, size_pt=16, bold=True)
    _style_alignment(toc_title, WD_ALIGN_PARAGRAPH.CENTER)
    toc_title.paragraph_format.space_before = Pt(0)
    toc_title.paragraph_format.space_after = Pt(18)
    toc_title.paragraph_format.first_line_indent = Pt(0)

    notice = styles.add_style("Notice", WD_STYLE_TYPE.PARAGRAPH)
    notice.base_style = normal
    _set_style_font(notice, name=_SONG, size_pt=10.5)
    _style_alignment(notice, WD_ALIGN_PARAGRAPH.CENTER)
    notice.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
    notice.paragraph_format.first_line_indent = Pt(0)


def _build_page(doc: Document) -> None:
    section = doc.sections[0]
    section.page_width = Cm(21)
    section.page_height = Cm(29.7)
    section.left_margin = Cm(3.17)
    section.right_margin = Cm(3.17)
    section.top_margin = Cm(2.54)
    section.bottom_margin = Cm(2.54)
    section.header_distance = Cm(1.5)
    section.footer_distance = Cm(1.8)

    footer = section.footer
    footer.is_linked_to_previous = False
    paragraph = footer.paragraphs[0]
    paragraph.style = doc.styles["Figure Caption"]
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.add_run("POC 审阅草稿 · 第 ")
    add_field(paragraph, "PAGE", "1")
    paragraph.add_run(" 页")


def _build_cover_and_toc(doc: Document) -> None:
    doc.add_paragraph("POC 技术标样稿", style="Cover Title")
    doc.add_paragraph("（非正式投标文件）", style="Cover Subtitle")
    doc.add_paragraph("项目名称：{{项目名称}}", style="Cover Meta")
    doc.add_paragraph("标段：{{标段名称}}", style="Cover Meta")
    doc.add_paragraph("投标单位：{{投标单位}}", style="Cover Meta")
    doc.add_paragraph("日期：{{日期}}", style="Cover Meta")
    doc.add_paragraph(
        "本模板仅定义版式，不含任何真实项目内容；导出时由程序替换占位符。",
        style="Notice",
    )
    doc.add_page_break()

    doc.add_paragraph("目录", style="TOC Title")
    toc_paragraph = doc.add_paragraph()
    toc_paragraph.paragraph_format.first_line_indent = Pt(0)
    add_field(toc_paragraph, 'TOC \\o "1-3" \\h \\z \\u', "（Word 打开后右键“更新域”生成目录）")


def build_template(output_path: str | Path | None = None) -> Path:
    """生成模板并覆盖写入。返回实际输出路径。"""
    target = Path(output_path) if output_path else DEFAULT_TEMPLATE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)

    doc = Document()
    _build_styles(doc)
    _build_page(doc)
    _build_cover_and_toc(doc)
    _enable_update_fields(doc)

    props = doc.core_properties
    props.title = "院技术标模板（POC 版式）"
    props.subject = TEMPLATE_SUBJECT
    props.author = "技术标 POC"
    props.comments = "仅含版式与占位符，不含任何真实项目内容。"
    props.category = "template"

    doc.save(str(target))
    return target
