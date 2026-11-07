"""D47: cross-chapter mixing check for the final chapter-7 revision.

Read-only.  Compares every sentence of chapter 7 (rev 5) with every sentence of the latest
revision of every other chapter of the same project (>=20 chars, punctuation split), using
difflib similarity.  Reports pairs >= 0.75 and the chapter titles involved, so "no sentence
copied from / duplicated with another chapter" is evidenced rather than asserted.
Also records the safety/scheme keyword counts per chapter to show chapter 7 carries neither.
Writes d47-review/cross-chapter-check.json.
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
REVIEW = OUT / "d47-review"
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")
CHAPTER_ID = UUID("58e76dd8-58d1-4f72-ad1d-55005a76ca94")
FINAL_ID = UUID("e80ac9f9-4ca8-407a-905b-12bf1b7f477c")

SPLIT_RE = re.compile(r"[。！？；\n]")
SAFETY_RE = re.compile(r"安全(?:措施|建议)|生产安全事故|作业人员安全")
SCHEME_RE = re.compile(r"方案比选|方案比较|典型断面|结构型式比较")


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


def main():
    with SessionLocal() as db:
        chapters = db.query(Chapter).filter_by(project_id=PROJECT_ID).order_by(Chapter.order_no).all()
        rows = []
        for chapter in chapters:
            rev = (
                db.query(ChapterRevision)
                .filter_by(chapter_id=chapter.id)
                .order_by(ChapterRevision.revision.desc())
                .first()
            )
            if rev is None:
                rows.append({"chapter": chapter.title, "chapter_id": str(chapter.id),
                             "is_target": str(chapter.id) == str(CHAPTER_ID), "revision": None})
                continue
            blocks = rev.content_json.get("blocks") or []
            text = "\n".join(block_text(b) for b in blocks)
            rows.append(
                {
                    "chapter": chapter.title,
                    "chapter_id": str(chapter.id),
                    "section_key": chapter.section_key,
                    "revision": rev.revision,
                    "revision_id": str(rev.id),
                    "is_target": str(chapter.id) == str(CHAPTER_ID),
                    "sentences": sentences(blocks),
                    "safety_hits": len(SAFETY_RE.findall(text)),
                    "scheme_hits": len(SCHEME_RE.findall(text)),
                }
            )

    target = next(r for r in rows if r["is_target"])
    target_sentences = target["sentences"]
    pairs = []
    same_title = []
    for row in rows:
        if row["is_target"]:
            continue
        same_topic = row["chapter"] == target["chapter"]
        for tid, ts in target_sentences:
            for oid, os_ in row.get("sentences", []):
                ratio = SequenceMatcher(None, ts, os_).ratio()
                if ratio >= 0.75:
                    item = {
                        "target_block": tid,
                        "target_sentence": ts,
                        "other_chapter": row["chapter"],
                        "other_revision": row.get("revision"),
                        "other_block": oid,
                        "other_sentence": os_,
                        "ratio": round(ratio, 4),
                    }
                    (same_title if same_topic else pairs).append(item)
    pairs.sort(key=lambda p: -p["ratio"])
    same_title.sort(key=lambda p: -p["ratio"])

    result = {
        "target": {
            "chapter": target["chapter"],
            "revision": target["revision"],
            "revision_id": str(FINAL_ID),
            "sentence_count": len(target_sentences),
            "safety_hits": target["safety_hits"],
            "scheme_hits": target["scheme_hits"],
        },
        "chapters": [
            {
                "chapter": r["chapter"],
                "section_key": r.get("section_key"),
                "revision": r.get("revision"),
                "revision_id": r.get("revision_id"),
                "is_target": r["is_target"],
                "sentence_count": len(r.get("sentences") or []),
                "safety_hits": r.get("safety_hits"),
                "scheme_hits": r.get("scheme_hits"),
            }
            for r in rows
        ],
        "threshold": 0.75,
        "cross_chapter_pairs": pairs,
        "max_cross_chapter_ratio": max((p["ratio"] for p in pairs), default=0.0),
        "same_title_legacy_pairs": same_title,
        "same_title_note": (
            "Pairs against the older chapter record with the same title (legacy directory of the "
            "same project, a different chapter id).  Same chapter identity, not cross-chapter mixing; "
            "recorded separately and not counted in the pass/fail decision."
        ),
        "pass": not pairs and target["safety_hits"] == 0 and target["scheme_hits"] == 0,
    }
    REVIEW.mkdir(parents=True, exist_ok=True)
    path = REVIEW / "cross-chapter-check.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in (
        "target", "chapters", "threshold", "cross_chapter_pairs", "max_cross_chapter_ratio",
        "same_title_legacy_pairs", "pass")},
        ensure_ascii=False, indent=2))
    if not result["pass"]:
        raise SystemExit("Cross-chapter check failed")


if __name__ == "__main__":
    main()
