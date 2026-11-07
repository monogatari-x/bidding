"""D50 Phase A: entity, original-text range, requirements and read-only demo-job snapshot.

The D50 task book assumed an active chapter titled "后续服务人员安排" and expected it in the
demo-job manifest.  Neither exists: the project's ten chapters follow the tender's ten-item
"方案内容清单", while the reference winning bid carries "十一、 后续服务" as an extra chapter
(its body heading at item 3514 is mis-styled as heading 4 under the suggestions chapter).
This script therefore records the absence, then creates the missing first-level chapter through
the product's own manual-create service (outline_plan.create_chapter_manual) so the chapter can
be generated, and records exactly what it did.

Writes d50-review/phase-a-entities.json.  Does not touch backend/app, the active skill root,
any candidate, versions/, the demo export job, or the five accepted chapter revisions.
"""
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision, ExportJob, Project, RequirementRevision, User
from app.services import outline_plan, skills

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d50-review"
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")
TITLE = "后续服务人员安排"
REFERENCE = OUT / "reference-docx.json"
DEMO_JOB = UUID("e7ae461d-6be0-4caf-9639-3ad7aa51f11f")
REQ_IDS: list[str] = []  # the active project has no requirement naming 后续服务; see requirement_scan
OBJECTIVE = (
    "说明设计文件提交后的后续服务范围、组织与到场安排、响应方式、变更与审查意见处理、"
    "服务记录与技术支持，与人员章的施工配合安排保持一致。"
)


def item_text(i: int, it: dict) -> dict:
    return {
        "item": i,
        "anchor": it.get("anchor"),
        "style": it.get("style_name") or it.get("kind"),
        "outline": it.get("outline"),
        "text": (it.get("text") or "").strip(),
    }


def main():
    REVIEW.mkdir(parents=True, exist_ok=True)
    reference = json.loads(REFERENCE.read_text("utf-8"))
    items = reference["items"]

    with SessionLocal() as db:
        project = db.get(Project, PROJECT_ID)
        project_requirements = (
            db.query(RequirementRevision)
            .filter_by(project_id=PROJECT_ID)
            .order_by(RequirementRevision.created_at)
            .all()
        )
        requirement_scan = {
            "active_project_requirement_count": len(project_requirements),
            "mentions_后续服务": [
                {"id": str(r.id), "category": r.category, "status": r.status,
                 "quote": (r.quote or "")[:200]}
                for r in project_requirements
                if "后续服务" in (r.quote or "")
            ],
            "mentions_服务人员": [
                {"id": str(r.id), "category": r.category, "status": r.status,
                 "quote": (r.quote or "")[:200]}
                for r in project_requirements
                if "服务人员" in (r.quote or "")
            ],
            "global_hits_note": (
                "全库检索『后续服务』只命中旧项目威远县越溪河（52e51056）的两条 service 要求"
                "（82569a4d superseded / bec3222f confirmed），均不属于本项目，不能挂到本章。"
            ),
        }
        active_rows = (
            db.query(Chapter)
            .filter_by(project_id=PROJECT_ID, archived=False)
            .order_by(Chapter.order_no)
            .all()
        )
        before_titles = [row.title for row in active_rows]
        matches = [row for row in active_rows if "后续服务" in (row.title or "")]
        created_now = False
        chapter = matches[0] if matches else None
        if chapter is None:
            user = db.query(User).filter_by(account="alice").one()
            body = SimpleNamespace(
                title=TITLE,
                objective=OBJECTIVE,
                target_length=3200,
                requirement_revision_ids=[UUID(x) for x in REQ_IDS],
                parent_id=None,
                order_no=len(active_rows) + 1,
            )
            chapter = outline_plan.create_chapter_manual(db, user, project, body)
            chapter.section_key = "content:11"
            chapter.source = "参考历史方案结构 第十一章 后续服务（招标方案内容清单共10项，本章为扩展章）"
            db.commit()
            db.refresh(chapter)
            created_now = True

        revisions = (
            db.query(ChapterRevision)
            .filter_by(chapter_id=chapter.id)
            .order_by(ChapterRevision.revision)
            .all()
        )
        requirements = [
            db.get(RequirementRevision, UUID(str(rid)))
            for rid in (chapter.requirement_revision_ids or [])
        ]
        cross = {}
        req_set = {str(r.id) for r in requirements if r}
        for chapter_row in db.query(Chapter).filter(Chapter.archived.is_(False)).all():
            for rid in chapter_row.requirement_revision_ids or []:
                if str(rid) in req_set:
                    cross.setdefault(str(rid), []).append(
                        {
                            "chapter": chapter_row.title,
                            "order_no": chapter_row.order_no,
                            "chapter_id": str(chapter_row.id),
                            "project_id": str(chapter_row.project_id),
                        }
                    )
        demo = db.get(ExportJob, DEMO_JOB)
        demo_manifest = demo.coverage_manifest or {}
        demo_chapters = demo_manifest.get("generated_chapters") or []
        all_rows = (
            db.query(Chapter)
            .filter_by(project_id=PROJECT_ID, archived=False)
            .order_by(Chapter.order_no)
            .all()
        )
        skill = skills.load_skill(root=Path("skills"))
        routings = {}
        for row in all_rows:
            guidance = skills.select_chapter_guidance(
                row.title, skill=skill, section_key=row.section_key
            )
            routings[row.title] = {
                "section_key": row.section_key,
                "key": guidance and guidance["key"],
                "outline_policy": guidance and guidance.get("outline_policy"),
            }

    # Original range: item 3514 (reference body heading "后续服务人员安排") to the end of the dump.
    # The reference TOC carries "十一、 后续服务" as a separate chapter, but the body has no level-3
    # heading for it; every following heading is level 4/5 and the dump ends at 3595.
    start = next(
        i for i, it in enumerate(items)
        if (it.get("text") or "").strip() == TITLE and i > 3000
    )
    end = len(items)
    range_items = [item_text(i, items[i]) for i in range(start, end)]
    body = [x for x in range_items if x["text"]]
    chars = sum(len(re.sub(r"\s", "", x["text"])) for x in body)
    style_counts: dict[str, int] = {}
    for x in body:
        style_counts[str(x["style"])] = style_counts.get(str(x["style"]), 0) + 1

    result = {
        "database_url": settings.database_url,
        "entity_absence_before": {
            "active_chapter_count": len(before_titles),
            "active_titles": before_titles,
            "titles_containing_后续服务": [r.title for r in matches],
            "demo_job_e7ae461d_generated_chapters": [
                {k: c.get(k) for k in ("id", "title", "revision", "revision_id")}
                for c in demo_chapters
            ],
            "demo_job_has_后续服务_entry": any(
                "后续服务" in json.dumps(c, ensure_ascii=False) for c in demo_chapters
            ),
            "tender_structure_note": (
                "招标『方案内容清单』为 10 项，第 10 项是合理化建议；参考中标方案另有"
                "『十一、 后续服务』一章，但正文标题在 3514 处被误设为 heading 4。"
            ),
        },
        "chapter_created_this_round": created_now,
        "requirement_scan": requirement_scan,
        "chapter": {
            "id": str(chapter.id),
            "order_no": chapter.order_no,
            "section_key": chapter.section_key,
            "title": chapter.title,
            "archived": bool(chapter.archived),
            "level": chapter.level,
            "status": chapter.status,
            "target_length": chapter.target_length,
            "source": chapter.source,
            "parent_id": str(chapter.parent_id) if chapter.parent_id else None,
            "requirement_revision_ids": [str(r) for r in (chapter.requirement_revision_ids or [])],
        },
        "revisions": [
            {
                "revision": r.revision,
                "id": str(r.id),
                "status": r.status,
                "block_count": len((r.content_json or {}).get("blocks") or []),
                "created_at": r.created_at.isoformat(),
            }
            for r in revisions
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
                "status": r.status,
            }
            for r in requirements
            if r
        ],
        "requirement_cross_chapter": cross,
        "demo_job_e7ae461d": {
            "id": str(demo.id),
            "created_at": demo.created_at.isoformat(),
            "status": demo.status,
            "chapter_total": demo_manifest.get("chapter_total"),
            "generated_count": demo_manifest.get("generated_count"),
        },
        "routing": {
            "skill_version": skill["version"],
            "skill_hash": skills.hash_file_index(skills.file_index(skill)),
            "chapter_card_count": len(skill["chapters"]),
            "new_chapter": routings[TITLE],
            "all": routings,
        },
        "original_range": {
            "reference_path": reference["path"],
            "reference_sha256": reference["sha256"],
            "start_item": start,
            "start_anchor": items[start].get("anchor"),
            "end_item_exclusive": end,
            "next_heading": None,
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
            "table_count": len([x for x in range_items if str(x["style"]).startswith("table")]),
            "image_placeholders": [
                x["text"] for x in range_items if x["text"] in ("流程图", "图", "示意图")
            ],
        },
    }
    path = REVIEW / "phase-a-entities.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("WROTE", path)


if __name__ == "__main__":
    main()
