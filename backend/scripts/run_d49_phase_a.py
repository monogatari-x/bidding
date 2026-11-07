"""D49 Phase A: entity, original-text range, requirements and read-only demo-job snapshot.

Read-only.  Writes d49-review/phase-a-entities.json.  Does not touch backend/app, the active
root, any candidate, versions/, the demo export job, or the four accepted chapter revisions.
"""
from pathlib import Path
from uuid import UUID
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision, ExportJob, RequirementRevision
from app.services import skills

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d49-review"
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")
TITLE = "对本工程勘察设计的合理化建议"
REFERENCE = OUT / "reference-docx.json"
DEMO_JOB = UUID("e435f803-c15b-43eb-8261-94067dfccefb")


def main():
    REVIEW.mkdir(parents=True, exist_ok=True)
    reference = json.loads(REFERENCE.read_text("utf-8"))
    items = reference["items"]

    def item_text(i: int) -> dict:
        it = items[i]
        return {
            "item": i,
            "anchor": it.get("anchor"),
            "style": it.get("style_name") or it.get("kind"),
            "outline": it.get("outline"),
            "text": (it.get("text") or "").strip(),
        }

    with SessionLocal() as db:
        chapter = (
            db.query(Chapter)
            .filter_by(project_id=PROJECT_ID, archived=False, title=TITLE)
            .one()
        )
        revisions = (
            db.query(ChapterRevision)
            .filter_by(chapter_id=chapter.id)
            .order_by(ChapterRevision.revision)
            .all()
        )
        same_title = (
            db.query(Chapter)
            .filter_by(title=TITLE)
            .order_by(Chapter.order_no)
            .all()
        )
        requirements = [
            db.get(RequirementRevision, UUID(str(rid)))
            for rid in (chapter.requirement_revision_ids or [])
        ]
        cross = {}
        for chapter_row in db.query(Chapter).filter(Chapter.archived.is_(False)).all():
            for rid in chapter_row.requirement_revision_ids or []:
                if str(rid) in {str(r.id) for r in requirements if r}:
                    cross.setdefault(str(rid), []).append(
                        {
                            "chapter": chapter_row.title,
                            "order_no": chapter_row.order_no,
                            "chapter_id": str(chapter_row.id),
                            "requirement_revision": str(rid),
                        }
                    )
        demo = db.get(ExportJob, DEMO_JOB)
        demo_manifest = demo.coverage_manifest or {}
        demo_chapters = demo_manifest.get("chapters") or demo_manifest.get("generated_chapters") or []
        active_roots = (
            db.query(Chapter)
            .filter_by(project_id=PROJECT_ID, archived=False)
            .order_by(Chapter.order_no)
            .all()
        )
        skill = skills.load_skill(root=Path("skills"))
        routings = {}
        for row in active_roots:
            guidance = skills.select_chapter_guidance(
                row.title, skill=skill, section_key=row.section_key
            )
            routings[row.title] = {
                "section_key": row.section_key,
                "key": guidance and guidance["key"],
                "outline_policy": guidance and guidance.get("outline_policy"),
            }

    # Original range: heading item 3461 up to (excluding) the next heading outside the chapter.
    # Typographically every heading of this chapter contains “建议”; the document has no further
    # level-3 heading, and item 3514 “后续服务人员安排” (heading 4) starts a different subject, so
    # the first heading after the start whose text does not contain “建议” is the boundary.
    start = next(i for i, it in enumerate(items)
                 if (it.get("text") or "").strip() == TITLE and i > 3000)
    end = next(
        i
        for i in range(start + 1, len(items))
        if str(items[i].get("style_name") or "").startswith("heading")
        and "建议" not in (items[i].get("text") or "")
    )
    range_items = [item_text(i) for i in range(start, end)]
    body = [x for x in range_items if x["text"]]
    chars = sum(len(re.sub(r"\s", "", x["text"])) for x in body)
    style_counts: dict[str, int] = {}
    for x in body:
        style_counts[str(x["style"])] = style_counts.get(str(x["style"]), 0) + 1

    result = {
        "database_url": settings.database_url,
        "chapter": {
            "id": str(chapter.id),
            "order_no": chapter.order_no,
            "section_key": chapter.section_key,
            "title": chapter.title,
            "archived": bool(chapter.archived),
            "parent_id": str(chapter.parent_id) if chapter.parent_id else None,
            "requirement_revision_ids": [str(r) for r in (chapter.requirement_revision_ids or [])],
        },
        "revisions": [
            {
                "revision": r.revision,
                "id": str(r.id),
                "status": r.status,
                "block_count": len(r.content_json.get("blocks") or []),
                "created_at": r.created_at.isoformat(),
            }
            for r in revisions
        ],
        "same_title_rows": [
            {
                "id": str(r.id),
                "project_id": str(r.project_id),
                "order_no": r.order_no,
                "archived": bool(r.archived),
            }
            for r in same_title
        ],
        "requirements": [
            {
                "id": str(r.id),
                "logical_id": str(r.logical_id),
                "revision": r.revision,
                "category": r.category,
                "score": r.score,
                "mandatory": r.mandatory,
                "disqualifying": r.is_disqualifying,
                "scope_type": r.scope_type,
                "quote": r.quote,
                "interpretation": r.interpretation,
                "status": r.status,
                "source_ids": [str(x) for x in (r.source_ids or [])],
            }
            for r in requirements
            if r
        ],
        "requirement_cross_chapter": cross,
        "demo_job_e435f803": {
            "id": str(demo.id),
            "created_at": demo.created_at.isoformat(),
            "status": demo.status,
            "manifest_keys": sorted(demo_manifest.keys()),
            "chapters": [
                c
                for c in demo_chapters
                if TITLE in json.dumps(c, ensure_ascii=False)
            ],
        },
        "routing": {
            "skill_version": skill["version"],
            "skill_hash": skills.hash_file_index(skills.file_index(skill)),
            "chapter_card_count": len(skill["chapters"]),
            "chapter_10": routings[TITLE],
            "all": routings,
        },
        "original_range": {
            "reference_path": reference["path"],
            "reference_sha256": reference["sha256"],
            "start_item": start,
            "start_anchor": items[start].get("anchor"),
            "end_item_exclusive": end,
            "next_heading": (items[end].get("text") or "").strip(),
            "item_count": len(range_items),
            "non_empty_count": len(body),
            "chars_excluding_space": chars,
            "style_counts": style_counts,
            "headings": [
                {"item": x["item"], "anchor": x["anchor"], "style": x["style"],
                 "outline": x["outline"], "text": x["text"]}
                for x in range_items
                if str(x["style"]).startswith("heading")
            ],
            "tables": 0,
            "images": 0,
        },
    }
    path = REVIEW / "phase-a-entities.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in (
        "chapter", "revisions", "same_title_rows", "requirements",
        "requirement_cross_chapter", "demo_job_e435f803", "routing", "original_range",
    )}, ensure_ascii=False, indent=2))
    print("WROTE", path)


if __name__ == "__main__":
    main()
