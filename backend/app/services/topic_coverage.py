"""D16：章节标题多主题展开与生成后覆盖校验（通用规则，不绑定任何项目/章节序号）。

用途：
- 一级章节标题里用“、”“，”“和”“及”“等”并列多个主题（如“质量、进度、保密等保证措施”）时，
  先把主题拆成清单，生成前要求每个主题至少一个小节，生成后逐主题检查 heading 是否覆盖；
- 缺失主题 → blocker issue TOPIC_NOT_COVERED，并触发一次自动重生成（带缺失主题提示）。

规则边界：
- 只在“并列连接”语义下切分；“与”不切分（避免把“项目理解与技术路线”误拆）；
- 括注（如“（框图）”）先剔除；“等”之后的部分视为共同后缀（如“等保证措施”），只取“等”之前且
  本身含分隔符的主干；
- 少于 2 个主题视为单主题章节，不做任何额外要求。
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

# 并列分隔符：顿号/逗号/分号/和/及/以及/等（“与”不切，避免误伤常见短语）
_SPLIT_RE = re.compile(r"[、，,；;]|以及|及|和|等")
_PAREN_RE = re.compile(r"[（(][^）)]*[）)]")
_STRIP_CHARS = " \t\r\n。；;、，,：:"
# 结构后缀：单独出现时不是主题
_SUFFIX_ONLY = {"保证措施", "保障措施", "措施", "方案", "内容", "工作", "分析", "建议", "要求"}


def _clean_title(title: str) -> str:
    return _PAREN_RE.sub("", str(title or "")).strip()


def expand_topics(title: str) -> list[str]:
    """把章节标题拆成主题清单；单主题时返回 [原标题]。"""
    raw = str(title or "").strip()
    cleaned = _clean_title(raw)
    if not cleaned:
        return []

    parts = [p.strip(_STRIP_CHARS) for p in _SPLIT_RE.split(cleaned)]
    parts = [p for p in parts if p and p not in _SUFFIX_ONLY]
    # 去重（保持顺序）
    seen: set[str] = set()
    topics: list[str] = []
    for part in parts:
        if part in seen:
            continue
        seen.add(part)
        topics.append(part)

    if len(topics) < 2:
        # 单主题：返回去掉括注的原标题，便于调用方统一处理
        return [cleaned or raw]
    return topics


def normalized(text: str) -> str:
    """主题/标题归一化：去空白与常见标点，便于包含/相似度比较。"""
    return re.sub(r"[\s。；;、，,：:（）()【】\[\]“”\"'·—\-]+", "", str(text or ""))


def topic_covered(topic: str, headings: list[str]) -> bool:
    """heading 文本是否覆盖主题：包含或相似度 ≥0.5。"""
    key = normalized(topic)
    if not key:
        return True
    for heading in headings:
        head = normalized(heading)
        if not head:
            continue
        if key in head:
            return True
        # 主题较长时允许标题是主题的一部分（如主题“勘察设计范围”，标题“勘察设计范围与内容”已包含）
        if len(head) >= 2 and head in key and len(head) >= max(2, len(key) // 2):
            return True
        if SequenceMatcher(None, key, head).ratio() >= 0.5:
            return True
    return False


def _heading_texts(blocks: list[dict]) -> list[str]:
    texts: list[str] = []
    for block in blocks or []:
        if isinstance(block, dict) and block.get("type") == "heading":
            text = str(block.get("text") or "").strip()
            if text:
                texts.append(text)
    return texts


def check_coverage(blocks: list[dict], title: str) -> dict:
    """生成后校验：返回 {topics, headings, covered, missing, multi}。"""
    topics = expand_topics(title)
    headings = _heading_texts(blocks)
    if len(topics) < 2:
        return {"topics": topics, "headings": headings, "covered": topics, "missing": [], "multi": False}
    covered = [topic for topic in topics if topic_covered(topic, headings)]
    missing = [topic for topic in topics if topic not in covered]
    return {
        "topics": topics,
        "headings": headings,
        "covered": covered,
        "missing": missing,
        "multi": True,
    }


def topic_prompt_requirements(title: str) -> str | None:
    """生成前注入的要求文本；单主题返回 None。"""
    topics = expand_topics(title)
    if len(topics) < 2:
        return None
    enumerated = "、".join(f"“{topic}”" for topic in topics)
    return (
        f"本章标题包含 {len(topics)} 个并列主题：{enumerated}。"
        "每个主题都必须至少有一个二级小节（heading level=2）直接出现该主题词，"
        "并在该小节下写足实质内容；不得只写其中一个主题。"
    )


def missing_topic_issue(title: str, coverage: dict) -> dict | None:
    missing = coverage.get("missing") or []
    if not missing:
        return None
    return {
        "code": "TOPIC_NOT_COVERED",
        "severity": "blocker",
        "message": (
            f"章节标题含 {len(coverage.get('topics') or [])} 个主题，"
            f"但正文小节标题未覆盖：{'、'.join(missing)}。"
        ),
        "detail": {
            "topics": coverage.get("topics") or [],
            "missing_topics": missing,
            "headings": coverage.get("headings") or [],
        },
    }


def missing_topic_instruction(title: str, missing: list[str]) -> str:
    return (
        f"上一次生成的正文缺少以下主题的小节：{'、'.join(missing)}。"
        f"请保留已有合格内容，并为每个缺失主题新增一个二级小节（heading level=2），"
        f"小节标题必须包含对应主题词（{'、'.join(missing)}），每个小节至少 3 段实质内容。"
    )
