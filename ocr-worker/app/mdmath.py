"""Markdown 公式定界符归一化。

PP-StructureV3 的 markdown 输出存在定界符卫生问题（实测 2026-11-11 挑战集）：
- 块级 `$$ content $$` / `content $$`（闭合 $$ 前有空格）
- 行内 `$ content$`（起始 $ 后有空格）
大量渲染器（GitHub、markdown-it-katex 等）要求 $ 紧贴内容，带空格即按普通文本处理。
对照同查看器可正常渲染的百度解析输出：两类问题均为 0。

实现：顺序配对状态机（第 1 个 $ 开、第 2 个 $ 闭），只剥定界符内侧空白。
纯正则无法区分开启/闭合定界符——`$A$ y $B$` 会被跨公式误配对（测试实证）。

已知限制：正文若有"美元符号+数字"且同行另有 $，顺序配对可能误伤——
规范/标书文本中 $ 基本只出现在公式里，风险可接受。
"""
from __future__ import annotations

import re

_BLOCK = re.compile(r"\$\$[ \t]*(.*?)[ \t]*\$\$", re.S)


def _normalize_inline(md: str) -> str:
    out: list[str] = []
    i, n = 0, len(md)
    while i < n:
        ch = md[i]
        if ch == "$":
            if i + 1 < n and md[i + 1] == "$":  # 块级定界符残留，原样跳过
                out.append("$$")
                i += 2
                continue
            j = md.find("$", i + 1)
            if j == -1 or md[j - 1] == "$" or (j + 1 < n and md[j + 1] == "$"):
                # 无闭合或撞上 $$ 边界：放弃配对，原样输出
                out.append(md[i:])
                break
            out.append("$" + md[i + 1 : j].strip(" \t") + "$")
            i = j + 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def normalize_math(md: str) -> str:
    """清理 markdown 中公式定界符内侧的多余空白（不动公式内容与外侧文本）。"""
    if not md or "$" not in md:
        return md
    md = _BLOCK.sub(lambda m: "$$" + m.group(1) + "$$", md)
    return _normalize_inline(md)


def math_hygiene(md: str) -> dict[str, int]:
    """按配对口径统计定界符内侧空白问题数（测试与自检用）。"""
    counts = {"block_inner_space": 0, "inline_inner_space": 0}
    if not md:
        return counts

    # 原样捕获（不吃空格），检查内容两端
    for m in re.finditer(r"\$\$(.*?)\$\$", md, re.S):
        content = m.group(1)
        if content.strip(" \t") and content != content.strip(" \t"):
            counts["block_inner_space"] += 1
    # 行内配对扫描（与 _normalize_inline 同口径）
    i, n = 0, len(md)
    while i < n:
        if md[i] == "$":
            if i + 1 < n and md[i + 1] == "$":
                i += 2
                continue
            j = md.find("$", i + 1)
            if j == -1 or md[j - 1] == "$" or (j + 1 < n and md[j + 1] == "$"):
                break
            content = md[i + 1 : j]
            if content != content.strip(" \t") and content.strip(" \t"):
                counts["inline_inner_space"] += 1
            i = j + 1
        else:
            i += 1
    return counts
