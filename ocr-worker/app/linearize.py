"""版面块 → 权威引用文本（线性化）。

规则（与下游 quote 校验兼容：_normalize_ws 折叠空白后连续子串匹配）：
- 按 reading_order 排序遍历块；
- title/text/header/footer/formula：直接取块文本；
- table：cells 按 (row, col) 排序，行内单元格以单空格连接，行间换行；
- figure：不产生文本（证据在 crop_ref 原图裁片）。

不变式：ok 页的 page["text"] 必须等于 linearize(page["blocks"])（tests 固定此口径）。
"""
from __future__ import annotations


def _table_text(cells: list[dict]) -> str:
    if not cells:
        return ""
    rows: dict[int, list[tuple[int, str]]] = {}
    for c in cells:
        rows.setdefault(int(c.get("row", 0)), []).append((int(c.get("col", 0)), str(c.get("text") or "")))
    lines = []
    for r in sorted(rows):
        line = " ".join(t for _, t in sorted(rows[r]) if t)
        if line:
            lines.append(line)
    return "\n".join(lines)


def linearize_text(blocks: list[dict]) -> str:
    parts: list[str] = []
    for b in sorted(blocks, key=lambda x: x.get("reading_order", 0)):
        btype = b.get("type")
        if btype == "figure":
            continue
        if btype == "table":
            t = _table_text(b.get("cells") or [])
            if t:
                parts.append(t)
            continue
        t = str(b.get("text") or "").strip()
        if t:
            parts.append(t)
    return "\n".join(parts)
