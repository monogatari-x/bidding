"""受限 HTML 表格清洗与单元格解析。

PP-StructureV3 输出的表格 HTML 直接来自模型，不清洗不入库：
- 只保留 table/tr/td/th/thead/tbody 白名单标签，其余标签剥除、script/style 内容整个丢弃；
- th 一律降级为 td；文本统一 HTML 转义后重建，杜绝脚本/外链/样式注入；
- 网格占位算法处理 rowspan/colspan：colspan 后的列号正确回填，跨行合并占位后续行；
- 产出 cells 结构（含 row/col/rowspan/colspan/text），供下游"评分项—分值—条件"成组对应；
- 解析导致单元格文本全部丢失时抛 ValueError（按页级失败处理），不静默吞内容。
"""
from __future__ import annotations

import re
from html import escape
from html.parser import HTMLParser

_ALLOWED_TAGS = {"table", "thead", "tbody", "tr", "td", "th"}
_CELL_TAGS = {"td", "th"}
_DROP_CONTENT_TAGS = {"script", "style"}
_HAS_CELL_TEXT = re.compile(r"<t[dh][^>]*>\s*\S", re.IGNORECASE)


def _span_val(raw) -> int:
    try:
        return max(1, min(int(str(raw)), 1000))  # 防御畸形超大 span
    except (TypeError, ValueError):
        return 1


class _TableSanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.cells: list[dict] = []
        self.row = -1
        self.occupied: dict[int, set[int]] = {}  # row -> 被占列集合
        self.pending_col = 0
        self._cell: dict | None = None
        self._text_parts: list[str] = []
        self._skip_depth = 0  # script/style 内容丢弃
        self.saw_table = False

    # ---- 占位辅助 ----
    def _next_free_col(self, row: int, start: int) -> int:
        occ = self.occupied.setdefault(row, set())
        col = start
        while col in occ:
            col += 1
        return col

    def _occupy(self, row: int, col: int, rowspan: int, colspan: int) -> None:
        for r in range(row, row + rowspan):
            occ = self.occupied.setdefault(r, set())
            for c in range(col, col + colspan):
                occ.add(c)

    # ---- 解析回调 ----
    def handle_starttag(self, tag, attrs):
        if self._skip_depth:
            if tag in _DROP_CONTENT_TAGS:
                self._skip_depth += 1
            return
        if tag in _DROP_CONTENT_TAGS:
            self._skip_depth = 1
            return
        if tag == "table":
            self.saw_table = True
            self.out.append("<table>")
            return
        if tag not in _ALLOWED_TAGS:
            return  # 未知标签剥除，文本保留
        if tag == "tr":
            self.row += 1
            self.pending_col = 0
            self.out.append("<tr>")
        elif tag in _CELL_TAGS:
            attrd = dict(attrs or {})
            rowspan = _span_val(attrd.get("rowspan"))
            colspan = _span_val(attrd.get("colspan"))
            col = self._next_free_col(self.row, self.pending_col)
            self._occupy(self.row, col, rowspan, colspan)
            attr_str = ""
            if rowspan > 1:
                attr_str += f' rowspan="{rowspan}"'
            if colspan > 1:
                attr_str += f' colspan="{colspan}"'
            self._cell = {"row": self.row, "col": col, "rowspan": rowspan, "colspan": colspan}
            self._text_parts = []
            self.out.append(f"<td{attr_str}>")
        else:  # thead / tbody
            self.out.append(f"<{tag}>")

    def handle_startendtag(self, tag, attrs):
        return  # 自闭合一律剥除

    def handle_endtag(self, tag):
        if self._skip_depth:
            if tag in _DROP_CONTENT_TAGS:
                self._skip_depth -= 1
            return
        if tag not in _ALLOWED_TAGS:
            return
        if tag in _CELL_TAGS:
            if self._cell is not None:
                self._cell["text"] = "".join(self._text_parts).strip()
                self.cells.append(self._cell)
                self.pending_col = self._cell["col"] + self._cell["colspan"]
                self._cell = None
                self._text_parts = []
            self.out.append("</td>")
        else:
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if self._skip_depth:
            return
        if self._cell is not None and data:
            self._text_parts.append(data)
            self.out.append(escape(data, quote=False))  # 输出 HTML 与 cells 同源同文


def sanitize_table_html(html: str) -> tuple[str, list[dict]]:
    """清洗一整个表格 HTML。返回 (clean_html, cells)。

    输入不含表格行、或解析后单元格文本全部丢失而原文有内容时抛 ValueError。
    """
    if not isinstance(html, str) or "<table" not in html.lower():
        raise ValueError("not a table html")
    parser = _TableSanitizer()
    try:
        parser.feed(html)
        parser.close()
    except Exception as exc:
        raise ValueError(f"table parse failed: {exc}") from exc
    if not parser.saw_table or parser.row < 0:
        raise ValueError("no rows found")
    if not parser.cells and _HAS_CELL_TEXT.search(html):
        raise ValueError("cell text lost during sanitize")
    body = "".join(parser.out)
    if "<thead" not in body and "<tbody" not in body:
        head, sep, rows = body.partition("<tr>")
        if sep:
            body = head + "<tbody><tr>" + rows
            close = body.rfind("</tr>")
            body = body[: close + len("</tr>")] + "</tbody>" + body[close + len("</tr>") :]
    return body, parser.cells
