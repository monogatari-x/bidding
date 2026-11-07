"""D16：全篇一致性终审（Consistency Pass）。

确定性检查（不调 LLM）：
1. 跨章重复段落：归一化后字符 n-gram 重叠 ≥0.8 → CROSS_CHAPTER_DUPLICATION（标注两章位置）；
2. 术语不一致：蓝图术语 usage 中声明“不写 X”的变体出现在其他章节 → TERM_INCONSISTENT；
3. 多主题覆盖复核：逐章复用 topic_coverage 的结果 → TOPIC_NOT_COVERED 汇总。

可选一次 LLM 复核：输出衔接/基调偏差建议（提示级 CONSISTENCY_LLM_SUGGESTION）。
结果写入 ConsistencyReport，可重复执行（单章重生成后重跑）。
"""
from __future__ import annotations

import json
import logging
import re
from uuid import UUID

from sqlalchemy.orm import Session

from app.llm import AnthropicCompatClient, LLMError
from app.models import Chapter, ChapterRevision, ConsistencyReport, DocumentBlueprint, Project, User
from app.services import audit
from app.services import topic_coverage

logger = logging.getLogger(__name__)

NGRAM_SIZE = 8
DUPLICATION_THRESHOLD = 0.8
MIN_PARAGRAPH_CHARS = 40
LLM_MAX_TOKENS = 4096
_PUNCT_RE = re.compile(r"[\s\W]+", re.UNICODE)
_VARIANT_RE = re.compile(r"(?:不写|不要写|禁用|勿用|不宜用|避免使用)\s*[“\"「]?([^”\"」，。；;、\s]+)")
_BLOCK_CODE_RE = re.compile(r"[\s\W]+", re.UNICODE)


def _normalize(text: str) -> str:
    return _PUNCT_RE.sub("", str(text or "")).lower()


def _roots(db: Session, project_id: UUID) -> list[Chapter]:
    return (
        db.query(Chapter)
        .filter(
            Chapter.project_id == project_id,
            Chapter.parent_id.is_(None),
            Chapter.level == 1,
            Chapter.archived.is_(False),
        )
        .order_by(Chapter.order_no, Chapter.created_at)
        .all()
    )


def _latest_revision(db: Session, chapter_id: UUID) -> ChapterRevision | None:
    return (
        db.query(ChapterRevision)
        .filter(ChapterRevision.chapter_id == chapter_id)
        .order_by(ChapterRevision.revision.desc())
        .first()
    )


def _paragraphs(revision: ChapterRevision | None) -> list[dict]:
    out: list[dict] = []
    for block in ((revision.content_json or {}).get("blocks") if revision else []) or []:
        if not isinstance(block, dict) or block.get("type") != "paragraph":
            continue
        text = str(block.get("text") or "").strip()
        if not text:
            continue
        out.append({"block_id": str(block.get("id") or ""), "text": text, "normalized": _normalize(text)})
    return out


def _chapter_text(revision: ChapterRevision | None) -> str:
    parts: list[str] = []
    for block in ((revision.content_json or {}).get("blocks") if revision else []) or []:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype in ("heading", "paragraph"):
            parts.append(str(block.get("text") or ""))
        elif btype == "list":
            parts.extend(str(item) for item in (block.get("items") or []))
        elif btype == "table":
            parts.extend(str(item) for item in (block.get("headers") or []))
            for row in block.get("rows") or []:
                parts.extend(str(item) for item in (row or []))
    return "\n".join(parts)


def _ngrams(text: str, size: int = NGRAM_SIZE) -> set[str]:
    if len(text) < size:
        return set()
    return {text[index : index + size] for index in range(len(text) - size + 1)}


def _duplication_issues(chapters: list[dict]) -> list[dict]:
    paragraphs: list[dict] = []
    for chapter in chapters:
        for paragraph in chapter["paragraphs"]:
            if len(paragraph["normalized"]) < MIN_PARAGRAPH_CHARS:
                continue
            paragraphs.append(
                {
                    "chapter_id": chapter["id"],
                    "chapter_title": chapter["title"],
                    "order_no": chapter["order_no"],
                    "block_id": paragraph["block_id"],
                    "text": paragraph["text"],
                    "normalized": paragraph["normalized"],
                    "grams": _ngrams(paragraph["normalized"]),
                }
            )

    index: dict[str, list[int]] = {}
    for position, paragraph in enumerate(paragraphs):
        for gram in paragraph["grams"]:
            index.setdefault(gram, []).append(position)

    seen_pairs: set[tuple[int, int]] = set()
    issues: list[dict] = []
    for positions in index.values():
        if len(positions) < 2:
            continue
        for i in range(len(positions)):
            for j in range(i + 1, len(positions)):
                left, right = positions[i], positions[j]
                if paragraphs[left]["chapter_id"] == paragraphs[right]["chapter_id"]:
                    continue
                pair = (left, right)
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                a, b = paragraphs[left], paragraphs[right]
                intersection = len(a["grams"] & b["grams"])
                if not intersection:
                    continue
                union = len(a["grams"] | b["grams"])
                containment = intersection / max(1, min(len(a["grams"]), len(b["grams"])))
                overlap = max(intersection / max(1, union), containment)
                if overlap < DUPLICATION_THRESHOLD:
                    continue
                issues.append(
                    {
                        "code": "CROSS_CHAPTER_DUPLICATION",
                        "severity": "major",
                        "message": (
                            f"第{a['order_no']}章「{a['chapter_title']}」与第{b['order_no']}章"
                            f"「{b['chapter_title']}」存在高度重复段落（n-gram 重叠 {overlap:.2f}）。"
                        ),
                        "detail": {
                            "overlap": round(overlap, 3),
                            "left": {
                                "chapter_id": a["chapter_id"],
                                "order_no": a["order_no"],
                                "title": a["chapter_title"],
                                "block_id": a["block_id"],
                                "snippet": a["text"][:120],
                            },
                            "right": {
                                "chapter_id": b["chapter_id"],
                                "order_no": b["order_no"],
                                "title": b["chapter_title"],
                                "block_id": b["block_id"],
                                "snippet": b["text"][:120],
                            },
                            "rule_source": "consistency",
                        },
                    }
                )
    return issues


def _terminology_issues(
    chapters: list[dict], blueprint_json: dict | None
) -> list[dict]:
    terms = [
        item
        for item in ((blueprint_json or {}).get("terminology") or [])
        if isinstance(item, dict) and str(item.get("term") or "").strip()
    ]
    if not terms:
        return []
    issues: list[dict] = []
    outputs = [(chapter, _normalize(chapter["text"])) for chapter in chapters]
    for item in terms:
        term = str(item.get("term") or "").strip()
        usage = str(item.get("usage") or "")
        variants = [match.strip() for match in _VARIANT_RE.findall(usage) if match.strip()]
        if not variants:
            continue
        appear = [chapter for chapter, text in outputs if _normalize(term) and _normalize(term) in text]
        if not appear:
            continue
        for variant in variants:
            key = _normalize(variant)
            if not key or key == _normalize(term):
                continue
            hits = [chapter for chapter, text in outputs if key in text]
            if not hits:
                continue
            issues.append(
                {
                    "code": "TERM_INCONSISTENT",
                    "severity": "major",
                    "message": (
                        f"术语“{term}”在全篇应统一，但第"
                        f"{'、'.join(str(chapter['order_no']) for chapter in hits)}章中出现变体“{variant}”。"
                    ),
                    "detail": {
                        "term": term,
                        "variant": variant,
                        "usage": usage,
                        "chapters": [
                            {
                                "chapter_id": chapter["id"],
                                "order_no": chapter["order_no"],
                                "title": chapter["title"],
                            }
                            for chapter in hits
                        ],
                        "rule_source": "consistency",
                    },
                }
            )
    return issues


def _topic_issues(chapters: list[dict]) -> list[dict]:
    issues: list[dict] = []
    for chapter in chapters:
        coverage = topic_coverage.check_coverage(chapter["blocks"], chapter["title"])
        if not coverage["multi"]:
            continue
        issue = topic_coverage.missing_topic_issue(chapter["title"], coverage)
        if issue is None:
            continue
        issue["message"] = f"第{chapter['order_no']}章「{chapter['title']}」：" + issue["message"]
        issue.setdefault("detail", {})["chapter_id"] = chapter["id"]
        issue["detail"]["order_no"] = chapter["order_no"]
        issue["detail"]["title"] = chapter["title"]
        issues.append(issue)
    return issues


def _llm_review(
    project: Project,
    chapters: list[dict],
    blueprint_json: dict | None,
) -> tuple[list[dict], str, dict]:
    system = (
        "你是水利水电工程技术标的总编审。只输出一个合法 JSON 对象，不要 Markdown 代码块，不要解释。\n"
        "任务：基于各章标题树与要点摘要，检查全篇衔接与文风基调是否一致，给出提示级建议。\n"
        "禁止复述正文、禁止新编数值；每条建议要指出章节序号与问题类型（衔接/基调/术语/重复）。\n"
        '输出结构：{"suggestions":[{"order":1,"type":"衔接","suggestion":"...","reason":"..."}]}'
    )
    lines = [f"项目名称：{project.name}"]
    if blueprint_json:
        style_basis = str(blueprint_json.get("style_basis") or "")
        if style_basis:
            lines.extend(["", "全篇文风基调：", style_basis])
        caution = str(blueprint_json.get("global_caution") or "")
        if caution:
            lines.extend(["", "全篇一致性注意事项：", caution])
    for chapter in chapters:
        lines.extend(["", f"第{chapter['order_no']}章 {chapter['title']}"])
        if chapter["headings"]:
            lines.append(f"小节：{'、'.join(chapter['headings'][:10])}")
        if chapter["objective"]:
            lines.append(f"目标：{chapter['objective'][:200]}")
    lines.extend(["", "请给不超过 8 条提示级建议。只输出 JSON。"])
    client = AnthropicCompatClient()
    result = client.chat(system, [{"role": "user", "content": "\n".join(lines)}], max_tokens=LLM_MAX_TOKENS, thinking=False)
    value = str(result.text or "").strip()
    if value.startswith("```"):
        value = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", value)
        value = re.sub(r"\s*```$", "", value)
    start, end = value.find("{"), value.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("找不到 JSON 对象")
    data = json.loads(value[start : end + 1])
    raw = data.get("suggestions")
    if not isinstance(raw, list):
        raise ValueError("suggestions 必须是数组")
    order_title = {chapter["order_no"]: chapter["title"] for chapter in chapters}
    issues: list[dict] = []
    for item in raw[:8]:
        if not isinstance(item, dict):
            continue
        suggestion = str(item.get("suggestion") or "").strip()
        if not suggestion:
            continue
        order = item.get("order")
        issues.append(
            {
                "code": "CONSISTENCY_LLM_SUGGESTION",
                "severity": "info",
                "message": suggestion[:400],
                "detail": {
                    "order_no": order if isinstance(order, int) else None,
                    "chapter_title": order_title.get(order) if isinstance(order, int) else None,
                    "type": str(item.get("type") or "建议"),
                    "reason": str(item.get("reason") or "")[:300],
                    "rule_source": "consistency_llm",
                },
            }
        )
    usage = {
        "model": result.model,
        "input_tokens": int(result.input_tokens or 0),
        "output_tokens": int(result.output_tokens or 0),
    }
    return issues, result.model, usage


def serialize_report(row: ConsistencyReport) -> dict:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "issues": row.issues or [],
        "summary": row.summary or {},
        "use_llm": bool(row.use_llm),
        "model": row.model,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "created_by": str(row.created_by) if row.created_by else None,
    }


def review_consistency(
    db: Session,
    user: User,
    project: Project,
    *,
    use_llm: bool = False,
) -> dict:
    roots = _roots(db, project.id)
    chapters: list[dict] = []
    for chapter in roots:
        revision = _latest_revision(db, chapter.id)
        blocks = (revision.content_json or {}).get("blocks") if revision else []
        headings = [
            str(block.get("text") or "").strip()
            for block in (blocks or [])
            if isinstance(block, dict) and block.get("type") == "heading"
        ]
        chapters.append(
            {
                "id": str(chapter.id),
                "order_no": chapter.order_no,
                "title": chapter.title,
                "objective": chapter.objective or "",
                "revision": revision.revision if revision else None,
                "blocks": blocks or [],
                "paragraphs": _paragraphs(revision),
                "text": _chapter_text(revision),
                "headings": [heading for heading in headings if heading],
            }
        )

    blueprint_row: DocumentBlueprint | None = (
        db.query(DocumentBlueprint)
        .filter(
            DocumentBlueprint.project_id == project.id,
            DocumentBlueprint.status == "active",
        )
        .order_by(DocumentBlueprint.version.desc())
        .first()
    )
    blueprint_json = blueprint_row.blueprint_json if blueprint_row else None

    issues: list[dict] = []
    issues.extend(_duplication_issues(chapters))
    issues.extend(_terminology_issues(chapters, blueprint_json))
    issues.extend(_topic_issues(chapters))

    usage = {"model": "", "input_tokens": 0, "output_tokens": 0}
    warnings: list[str] = []
    if blueprint_json is None:
        warnings.append("未启用全篇蓝图，术语一致性检查已跳过（可先在 P04 生成并启用蓝图）。")
    if use_llm:
        try:
            llm_issues, model, llm_usage = _llm_review(project, chapters, blueprint_json)
            issues.extend(llm_issues)
            usage = llm_usage
        except (LLMError, ValueError, json.JSONDecodeError) as exc:
            warnings.append(f"LLM 复核失败（{type(exc).__name__}），已保留规则检测结果：{str(exc)[:120]}")

    by_code: dict[str, int] = {}
    for issue in issues:
        by_code[issue["code"]] = by_code.get(issue["code"], 0) + 1
    duplicate_pairs = sum(
        1 for issue in issues if issue["code"] == "CROSS_CHAPTER_DUPLICATION"
    )
    summary = {
        "chapters_checked": len(chapters),
        "chapters_with_revision": sum(1 for chapter in chapters if chapter["revision"]),
        "issues_total": len(issues),
        "by_code": by_code,
        "duplicate_pairs": duplicate_pairs,
        "blocker": sum(1 for issue in issues if issue.get("severity") == "blocker"),
        "major": sum(1 for issue in issues if issue.get("severity") == "major"),
        "minor": sum(1 for issue in issues if issue.get("severity") == "minor"),
        "info": sum(1 for issue in issues if issue.get("severity") == "info"),
        "terminology_terms": len((blueprint_json or {}).get("terminology") or []),
        "blueprint_version": blueprint_row.version if blueprint_row else None,
    }

    row = ConsistencyReport(
        tenant_id=user.tenant_id,
        project_id=project.id,
        issues=issues,
        summary=summary,
        use_llm=bool(use_llm),
        model=usage.get("model") or "",
        created_by=user.id,
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        user,
        "consistency.review",
        "project",
        project.id,
        {
            "report_id": str(row.id),
            "issues": len(issues),
            "by_code": by_code,
            "use_llm": bool(use_llm),
            "model": usage.get("model") or None,
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
        },
    )
    db.commit()
    db.refresh(row)
    payload = serialize_report(row)
    payload["warnings"] = warnings
    payload["usage"] = usage
    return payload


def latest_report(db: Session, project_id: UUID) -> dict | None:
    row = (
        db.query(ConsistencyReport)
        .filter(ConsistencyReport.project_id == project_id)
        .order_by(ConsistencyReport.created_at.desc())
        .first()
    )
    return serialize_report(row) if row else None
