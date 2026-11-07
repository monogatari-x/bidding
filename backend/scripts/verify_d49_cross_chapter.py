"""D49: cross-chapter mixing check for the generated chapter-9 (suggestions) revision.

Read-only.  Compares every sentence of chapter 9 (the new revision) with every sentence of the latest
revision of every other chapter of the same project (>=20 chars, punctuation split), using difflib
similarity.  Pairs >= 0.75 are reported with the chapter titles involved, so "the suggestions chapter
does not restate the scheme, guarantee-measure, difficulty or safety chapters" is evidenced rather
than asserted.

Archived rows carrying the same chapter title are the project's older directory records; their pairs
are reported separately as same-title legacy and do not count in the pass/fail decision.
Writes d49-review/cross-chapter-check.json.
"""
from pathlib import Path
from uuid import UUID
from difflib import SequenceMatcher
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d49-review"
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")
CHAPTER_ID = UUID("f4ace8c4-b2f6-46b3-baf8-8a6858e826cb")
FINAL_ID = UUID("1f5e4b57-87ce-4417-b487-d06463388598")
TITLE = "对本工程勘察设计的合理化建议"

SPLIT_RE = re.compile(r"[。！？；\n]")
SAFETY_RE = re.compile(r"安全保证措施章|安全措施章|生产安全事故|作业人员安全")
SCHEME_RE = re.compile(r"方案比选|方案比较|典型断面|结构型式比较|堤型比选")
MEASURES_RE = re.compile(r"质量保证体系|三级检查|三校两审|保证措施章")
DIFFICULTY_RE = re.compile(r"难点清单|重点难点|难点分析章")


def block_text(block: dict) -> str:
    if block.get("type") == "table":
        return " ".join(" ".join(str(c) for c in row) for row in block.get("rows") or [])
    return str(block.get("text") or "")


def sentences(blocks: list[dict]) -> list[tuple[str, str]]:
    out = []
    for block in blocks:
        for piece in SPLIT_RE.split(block_text(block)):
            piece = piece.strip()
            if len(piece) >= 20:
                out.append((block["id"], piece))
    return out


def normalized(title: str) -> str:
    return re.sub(r"[\s、，,：:（）()]", "", title or "")


def main():
    with SessionLocal() as db:
        chapters = (
            db.query(Chapter)
            .filter_by(project_id=PROJECT_ID)
            .order_by(Chapter.order_no)
            .all()
        )
        rows = []
        for chapter in chapters:
            rev = (
                db.query(ChapterRevision)
                .filter_by(chapter_id=chapter.id)
                .order_by(ChapterRevision.revision.desc())
                .first()
            )
            if str(chapter.id) == str(CHAPTER_ID):
                rev = db.get(ChapterRevision, FINAL_ID)
            row = {
                "chapter": chapter.title,
                "chapter_id": str(chapter.id),
                "section_key": chapter.section_key,
                "order_no": chapter.order_no,
                "archived": bool(chapter.archived),
                "is_target": str(chapter.id) == str(CHAPTER_ID),
                "revision": rev.revision if rev else None,
                "revision_id": str(rev.id) if rev else None,
            }
            if rev is not None:
                blocks = rev.content_json.get("blocks") or []
                text = "\n".join(block_text(b) for b in blocks)
                row["sentences"] = sentences(blocks)
                row["safety_hits"] = len(SAFETY_RE.findall(text))
                row["scheme_hits"] = len(SCHEME_RE.findall(text))
                row["measures_hits"] = len(MEASURES_RE.findall(text))
                row["difficulty_hits"] = len(DIFFICULTY_RE.findall(text))
            rows.append(row)

    target = next(r for r in rows if r["is_target"])
    target_sentences = target.get("sentences") or []
    pairs = []
    same_title = []
    for row in rows:
        if row["is_target"] or not row.get("sentences"):
            continue
        same_topic = normalized(row["chapter"]) == normalized(target["chapter"])
        for tid, ts in target_sentences:
            for oid, os_ in row["sentences"]:
                ratio = SequenceMatcher(None, ts, os_).ratio()
                if ratio >= 0.75:
                    item = {
                        "target_block": tid,
                        "target_sentence": ts,
                        "other_chapter": row["chapter"],
                        "other_chapter_id": row["chapter_id"],
                        "other_archived": row["archived"],
                        "other_revision": row.get("revision"),
                        "other_block": oid,
                        "other_sentence": os_,
                        "ratio": round(ratio, 4),
                    }
                    (same_title if same_topic else pairs).append(item)
    pairs.sort(key=lambda p: -p["ratio"])
    same_title.sort(key=lambda p: -p["ratio"])

    per_chapter = [
        {
            "chapter": r["chapter"],
            "order_no": r["order_no"],
            "section_key": r["section_key"],
            "archived": r["archived"],
            "revision": r.get("revision"),
            "revision_id": r.get("revision_id"),
            "is_target": r["is_target"],
            "sentence_count": len(r.get("sentences") or []),
            "safety_hits": r.get("safety_hits"),
            "scheme_hits": r.get("scheme_hits"),
            "measures_hits": r.get("measures_hits"),
            "difficulty_hits": r.get("difficulty_hits"),
            "max_pair_ratio": max(
                (p["ratio"] for p in pairs if p["other_chapter_id"] == r["chapter_id"]),
                default=0.0,
            ),
        }
        for r in rows
    ]

    result = {
        "target": {
            "chapter": target["chapter"],
            "chapter_id": str(CHAPTER_ID),
            "revision": target.get("revision"),
            "revision_id": str(FINAL_ID),
            "sentence_count": len(target_sentences),
            "safety_hits": target.get("safety_hits"),
            "scheme_hits": target.get("scheme_hits"),
            "measures_hits": target.get("measures_hits"),
            "difficulty_hits": target.get("difficulty_hits"),
        },
        "chapters": per_chapter,
        "threshold": 0.75,
        "cross_chapter_pairs": pairs,
        "max_cross_chapter_ratio": max((p["ratio"] for p in pairs), default=0.0),
        "same_title_legacy_pairs": same_title,
        "same_title_note": (
            "Pairs against older chapter records with the same title (archived directory rows of the "
            "same project, different chapter ids).  Same chapter identity, not cross-chapter mixing; "
            "recorded separately and not counted in the pass/fail decision."
        ),
        "pass": not pairs,
    }
    REVIEW.mkdir(parents=True, exist_ok=True)
    path = REVIEW / "cross-chapter-check.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in (
        "target", "chapters", "threshold", "cross_chapter_pairs", "max_cross_chapter_ratio",
        "same_title_legacy_pairs", "pass")}, ensure_ascii=False, indent=2))
    print("WROTE", path)
    if not result["pass"]:
        raise SystemExit("Cross-chapter check failed")


if __name__ == "__main__":
    main()
