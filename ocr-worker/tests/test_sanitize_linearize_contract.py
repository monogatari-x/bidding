"""清洗/线性化/契约单元测试。"""
from __future__ import annotations

import pytest

from app import contract
from app.linearize import linearize_text
from app.sanitize import sanitize_table_html


# ---- sanitize ----
def test_sanitize_basic_table():
    html = '<table border="1"><tr><th>标准名称</th><th>得分</th></tr><tr><td onclick="evil()">堤防设计</td><td>5</td></tr></table>'
    clean, cells = sanitize_table_html(html)
    assert "<table>" in clean and "</table>" in clean
    assert "onclick" not in clean and "border" not in clean and "<th" not in clean
    assert len(cells) == 4
    assert cells[0] == {"row": 0, "col": 0, "rowspan": 1, "colspan": 1, "text": "标准名称"}
    assert cells[2]["text"] == "堤防设计"
    assert cells[2]["row"] == 1


def test_sanitize_strips_script_and_keeps_text():
    html = "<table><tr><td><script>alert(1)</script>安全<markup>文本</markup></td></tr></table>"
    clean, cells = sanitize_table_html(html)
    assert "script" not in clean.lower() and "alert" not in clean
    assert cells[0]["text"] == "安全文本"
    assert "安全文本" in clean


def test_sanitize_span_cells():
    html = '<table><tr><td rowspan="2" colspan="2">跨区</td><td>5</td></tr><tr><td>其他</td></tr></table>'
    clean, cells = sanitize_table_html(html)
    assert 'rowspan="2"' in clean and 'colspan="2"' in clean
    assert cells[0]["rowspan"] == 2 and cells[0]["colspan"] == 2
    assert cells[1]["col"] == 2  # colspan 占两列，同行下一格从第 2 列起
    assert cells[2]["row"] == 1 and cells[2]["col"] == 2  # 跨行合并占位后回填列号


def test_sanitize_escapes_text():
    clean, cells = sanitize_table_html("<table><tr><td>a & b</td></tr></table>")
    assert "&amp;" in clean
    assert cells[0]["text"] == "a & b"


def test_sanitize_fails_loud_on_text_loss():
    """非正规标签吞掉单元格文本时，显式失败而不是静默丢内容。"""
    with pytest.raises(ValueError):
        sanitize_table_html("<table><tr><td>a<b & c</td></tr></table>")


def test_sanitize_rejects_non_table():
    with pytest.raises(ValueError):
        sanitize_table_html("<p>hello</p>")
    with pytest.raises(ValueError):
        sanitize_table_html("<table></table>")


# ---- linearize ----
def _block(i, btype, text="", **kw):
    return contract.make_block(1, i, btype, [0, 0, 10, 10], text, **kw)


def test_linearize_reading_order():
    blocks = [
        _block(1, "text", "正文一", reading_order=2),
        _block(0, "title", "大标题", reading_order=1),
    ]
    assert linearize_text(blocks) == "大标题\n正文一"


def test_linearize_table_row_major():
    cells = [
        {"row": 0, "col": 0, "rowspan": 1, "colspan": 1, "text": "项目"},
        {"row": 0, "col": 1, "rowspan": 1, "colspan": 1, "text": "分值"},
        {"row": 1, "col": 0, "rowspan": 1, "colspan": 1, "text": "堤防设计"},
        {"row": 1, "col": 1, "rowspan": 1, "colspan": 1, "text": "5"},
    ]
    blocks = [_block(0, "table", "", table_ref="table_1", cells=cells, reading_order=1)]
    text = linearize_text(blocks)
    assert text == "项目 分值\n堤防设计 5"


def test_linearize_skips_figure():
    blocks = [_block(0, "text", "前文"), _block(1, "figure", "", crop_ref="artifacts/x.png"),
              _block(2, "text", "后文")]
    assert linearize_text(blocks) == "前文\n后文"


def test_linearize_page_invariant():
    """ok 页的 text 必须等于 linearize(blocks)——引用校验同一口径。"""
    cells = [{"row": 0, "col": 0, "rowspan": 1, "colspan": 1, "text": "A"},
             {"row": 0, "col": 1, "rowspan": 1, "colspan": 1, "text": "B"}]
    blocks = [_block(0, "text", "hello"), _block(1, "table", "", table_ref="t", cells=cells),
              _block(2, "formula", "$x=y$")]
    text = linearize_text(blocks)
    page = contract.make_page_result(1, status="ok", text=text, page_meta={}, blocks=blocks)
    assert page["text"] == linearize_text(page["blocks"])


# ---- contract ----
def test_validate_page_ok():
    blocks = [_block(0, "text", "t")]
    page = contract.make_page_result(1, status="ok", text=linearize_text(blocks),
                                     page_meta={"width_px": 1, "height_px": 1}, blocks=blocks,
                                     html_tables={})
    assert contract.validate_page(page) == []


def test_validate_page_problems():
    page = {"page_no": 1, "status": "nope"}
    issues = contract.validate_page(page)
    assert any("bad status" in i for i in issues)
    bad_block_page = {
        "page_no": 1, "status": "ok", "text": "", "page_meta": {},
        "elapsed_ms": 1, "blocks": [
            {"block_id": "dup", "type": "text"},
            {"block_id": "dup", "type": "text"},
            {"block_id": "b3", "type": "alien", "bbox": [1, 2, 3]},
        ],
        "html_tables": {},
    }
    # 表格引用缺失
    page2 = {
        "page_no": 1, "status": "ok", "text": "", "page_meta": {}, "elapsed_ms": 1,
        "blocks": [{"block_id": "b1", "type": "table", "table_ref": "table_9"}],
        "html_tables": {},
    }
    issues2 = contract.validate_page(page2)
    assert any("unknown table" in i for i in issues2)


def test_failed_page_requires_error():
    page = contract.make_page_result(1, status="failed", text="", page_meta={}, error={"code": "X", "message": "y"})
    assert contract.validate_page(page) == []


def test_config_fingerprint_stable_and_sensitive():
    a = contract.config_fingerprint({"render_scale": 2.0}, {"paddleocr": "3.7.0"})
    b = contract.config_fingerprint({"render_scale": 2.0}, {"paddleocr": "3.7.0"})
    c = contract.config_fingerprint({"render_scale": 2.5}, {"paddleocr": "3.7.0"})
    d = contract.config_fingerprint({"render_scale": 2.0}, {"paddleocr": "3.7.1"})
    assert a == b
    assert a != c and a != d


# ---- 表格网格宽度一致性 ----
def test_grid_width_detects_rowspan_overflow():
    """p31 实测形态：rowspan 多跨一行 → 该行宽度+1 → 检出。"""
    from app.engine import _grid_width_issues
    cells = [
        {"row": 0, "col": 0, "rowspan": 6, "colspan": 1, "text": "设计大纲（5 分）"},
        {"row": 0, "col": 1, "rowspan": 5, "colspan": 1, "text": "设计大纲"},
        {"row": 0, "col": 2, "rowspan": 1, "colspan": 1, "text": "a"},
        {"row": 1, "col": 2, "rowspan": 1, "colspan": 1, "text": "b"},
        {"row": 5, "col": 1, "rowspan": 1, "colspan": 1, "text": "投标报价"},
        {"row": 5, "col": 2, "rowspan": 1, "colspan": 1, "text": "商务标"},
        {"row": 5, "col": 3, "rowspan": 1, "colspan": 1, "text": "评标基准价"},
    ]
    msg = _grid_width_issues(cells)
    assert msg and "宽度不一致" in msg and "第5行=4列" in msg


def test_grid_width_ok_for_regular_table():
    from app.engine import _grid_width_issues
    cells = [
        {"row": 0, "col": 0, "rowspan": 2, "colspan": 1, "text": "A"},
        {"row": 0, "col": 1, "rowspan": 1, "colspan": 1, "text": "B"},
        {"row": 1, "col": 1, "rowspan": 1, "colspan": 1, "text": "C"},
    ]
    assert _grid_width_issues(cells) is None


def test_grid_width_ok_with_empty_cells():
    """P-III 表形态：空文本单元格存在 → 宽度一致，不误报。"""
    from app.engine import _grid_width_issues
    cells = [
        {"row": 0, "col": 0, "rowspan": 1, "colspan": 1, "text": "0.75"},
        {"row": 0, "col": 1, "rowspan": 1, "colspan": 1, "text": "5.68"},
        {"row": 0, "col": 2, "rowspan": 1, "colspan": 1, "text": ""},
        {"row": 1, "col": 0, "rowspan": 1, "colspan": 1, "text": "0.80"},
        {"row": 1, "col": 1, "rowspan": 1, "colspan": 1, "text": "6.13"},
        {"row": 1, "col": 2, "rowspan": 1, "colspan": 1, "text": ""},
    ]
    assert _grid_width_issues(cells) is None


# ---- markdown 公式定界符归一化 ----
def test_normalize_block_delimiter_spaces():
    from app.mdmath import normalize_math
    assert normalize_math("$$ K V\leqslant 0.25f_c b h_0 $$") == "$$K V\leqslant 0.25f_c b h_0$$"
    assert normalize_math("前文 $$D=\frac{a}{b}$$ 后文") == "前文 $$D=\frac{a}{b}$$ 后文"  # 已干净不动


def test_normalize_inline_lead_trail_space():
    from app.mdmath import normalize_math
    assert normalize_math("$ \gamma_{0}$系数") == "$\gamma_{0}$系数"
    assert normalize_math("取$N=0.3f_cA$ ，此处") == "取$N=0.3f_cA$ ，此处"  # 外侧空格不动
    assert normalize_math("$ x + y $") == "$x + y$"


def test_normalize_keeps_clean_content_intact():
    from app.mdmath import normalize_math
    src = "当 $N>0.3f_{\mathrm{c}}A$ 时取 $1 \times 10^{-3}$，见式 $$Y=R+e+A$$"
    assert normalize_math(src) == src


def test_math_hygiene_counts():
    from app.mdmath import math_hygiene, normalize_math
    dirty = "a $$ x$$ b $ y$ c"
    h = math_hygiene(dirty)
    assert h["block_inner_space"] >= 1 and h["inline_inner_space"] >= 1
    assert all(v == 0 for v in math_hygiene(normalize_math(dirty)).values())


def test_normalize_does_not_glue_adjacent_formulas():
    """相邻两个行内公式之间，前闭后开不得误配对吞掉中间文本。"""
    from app.mdmath import normalize_math
    src = "取 $A$ 与 $B$ 之和"
    assert normalize_math(src) == src
