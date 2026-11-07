"""D16：前情摘要（跨章连贯）。

为“正在生成的这一章”装配前序一级章节的标题树 + 3 句要点摘要 + 全篇术语表，
作为提示词片段注入。硬约束：
- 摘要只由 chapter.heading / objective / requirement_responses 生成，**不携带正文数值**；
- 不调用 LLM；
- 输出 ≤ max_chars（默认 2500）；超长时优先丢弃最早章节，保留最近的前情。
"""
from __future__ import annotations

import re
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import Chapter, ChapterRevision, Project

MAX_CONTEXT_CHARS = 2500
MAX_PRIOR_CHAPTERS = 8
MAX_TERMINOLOGY = 12
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？；;])")


def _has_digits(text: str) -> bool:
    return bool(_NUMBER_RE.search(text or ""))


def _clean_sentence(text: str, fallback: str) -> str:
    """单句摘要：去空白与数字（摘要不允许携带正文数值）。"""
    value = re.sub(r"\s+", "", str(text or "")).strip()
    if not value:
        return fallback
    if _has_digits(value):
        # 去掉含数字的分句，避免把正文数值带到下一章
        pieces = [p for p in re.split(r"[，,；;]", value) if p and not _has_digits(p)]
        value = "，".join(pieces).strip()
    return value or fallback


def _latest_revision(db: Session, chapter_id: UUID) -> ChapterRevision | None:
    return (
        db.query(ChapterRevision)
        .filter(ChapterRevision.chapter_id == chapter_id)
        .order_by(ChapterRevision.revision.desc())
        .first()
    )


def _sub_headings(revision: ChapterRevision | None, children: list[Chapter]) -> list[str]:
    if revision is not None:
        blocks = (revision.content_json or {}).get("blocks") or []
        headings = [
            str(block.get("text") or "").strip()
            for block in blocks
            if isinstance(block, dict)
            and block.get("type") == "heading"
            and str(block.get("text") or "").strip()
        ]
        if headings:
            return headings[:8]
    return [child.title for child in children][:8]


def _summary_sentences(
    chapter: Chapter, revision: ChapterRevision | None, headings: list[str]
) -> list[str]:
    sentences: list[str] = []
    objective = chapter.objective or ""
    first = _clean_sentence(
        objective, f"围绕“{chapter.title}”说明工作理解与响应思路"
    )
    if not first.endswith(("。", "；", "！", "？")):
        first += "。"
    sentences.append(first)
    if headings:
        sentences.append(f"正文小节包括：{'、'.join(headings[:6])}。")
    responses = (revision.content_json or {}).get("requirement_responses") if revision else None
    if responses:
        stale = bool(getattr(revision, 'needs_recheck', False)) or any(
            item.get('review_basis_stale') for item in responses)
        covered = sum(1 for item in responses if item.get("coverage") == "addressed" and not item.get('review_basis_stale'))
        partial = sum(1 for item in responses if item.get("coverage") != "addressed")
        if stale:
            sentences.append("本章修改前的要求响应记录尚待按当前正文复核。")
        elif covered == len(responses):
            sentences.append("本章关联的招标要求均已作响应。")
        elif covered or partial:
            sentences.append("本章关联的部分招标要求仍需补充说明。")
    else:
        sentences.append("本章正文尚未生成，仅已知标题与目标。")
    return sentences[:3]


def build_prior_context(
    db: Session,
    project: Project,
    chapter: Chapter,
    *,
    blueprint_json: dict | None = None,
    max_chars: int = MAX_CONTEXT_CHARS,
) -> dict:
    """返回 {text, chapters, terminology_count, truncated}；text 可直接注入提示词。"""
    roots = (
        db.query(Chapter)
        .filter(
            Chapter.project_id == project.id,
            Chapter.parent_id.is_(None),
            Chapter.level == 1,
            Chapter.archived.is_(False),
            Chapter.order_no < chapter.order_no,
        )
        .order_by(Chapter.order_no, Chapter.created_at)
        .all()
    )
    roots = roots[-MAX_PRIOR_CHAPTERS:]

    blocks: list[str] = []
    chapter_briefs: list[dict] = []
    for root in roots:
        children = (
            db.query(Chapter)
            .filter(
                Chapter.project_id == project.id,
                Chapter.parent_id == root.id,
                Chapter.archived.is_(False),
            )
            .order_by(Chapter.order_no, Chapter.created_at)
            .all()
        )
        revision = _latest_revision(db, root.id)
        headings = _sub_headings(revision, children)
        sentences = _summary_sentences(root, revision, headings)
        lines = [f"- {root.order_no}. {root.title}"]
        if headings:
            lines.append(f"  小节：{'、'.join(headings[:8])}")
        for sentence in sentences:
            lines.append(f"  要点：{sentence}")
        chapter_briefs.append(
            {
                "chapter_id": str(root.id),
                "order_no": root.order_no,
                "title": root.title,
                "headings": headings,
                "summary": sentences,
                "has_revision": revision is not None,
            }
        )
        blocks.append("\n".join(lines))

    terminology_lines: list[str] = []
    for item in (blueprint_json or {}).get("terminology") or []:
        if not isinstance(item, dict):
            continue
        term = str(item.get("term") or "").strip()
        if not term:
            continue
        definition = str(item.get("definition") or "").strip()
        usage = str(item.get("usage") or "").strip()
        detail = definition or usage
        terminology_lines.append(f"- {term}：{detail}" if detail else f"- {term}")
        if len(terminology_lines) >= MAX_TERMINOLOGY:
            break

    # 超长时先丢最早章节（保留最近的前情）
    truncated = False
    while True:
        header = ["【前情摘要（仅标题树与要点，不含正文数值）】"]
        if terminology_lines:
            header.extend(["", "全篇统一术语：", *terminology_lines])
        text = "\n".join(header + (["", *blocks] if blocks else []))
        if len(text) <= max_chars:
            break
        if blocks:
            blocks.pop(0)
            chapter_briefs.pop(0)
            truncated = True
            continue
        # 只剩术语也超长：按字符硬截断
        text = text[:max_chars]
        truncated = True
        break
    if not blocks and not terminology_lines:
        text = ""
    return {
        "text": text,
        "chapters": chapter_briefs,
        "terminology_count": len(terminology_lines),
        "truncated": truncated,
    }
