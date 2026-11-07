"""D50 Phase D prerequisite: map the active project's post-submission service requirements to
chapter 11 (P04 mapping) and record exactly which ones, before the single generation run.

Phase A scanned only the literal words 后续服务 / 服务人员 and found nothing, which was accurate but
incomplete: the tender phrases the same obligation as 技术交底 / 施工配合 / 参加验收 / 服务期限.
This script lists those current (candidate/confirmed) requirements, maps the directly relevant ones,
records cross-chapter usage and writes d50-review/phase-a-requirements-mapping.json.

Uses the product's own update path (chapter_generation.update_chapter), i.e. the same code the P04
screen calls.  Only the local development database is written.
"""
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Chapter, RequirementRevision, User
from app.services import chapter_generation as cg

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d50-review"
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")
CHAPTER_ID = UUID("537a131c-208e-49dd-a30e-34ca5b553b7e")
MAPPED = [
    "706aa99a-0372-41cf-afb0-2a43aa9aab75",  # 施工期间配合服务：技术交底、施工现场服务、参与验收/试运行
    "a8073a09-04d0-46c6-98ff-455f99ad40f8",  # 发包人组织技术交底会，设计人交底
    "b9339da6-9ca9-47da-a88f-59597fe96466",  # 设计服务范围：技术交底、施工配合、参加竣工验收
    "f35f2f4b-23a4-4ebb-9673-cd0c9ca877aa",  # 5.3.4 工作范围（含技术交底、施工配合、试车、竣工验收）
    "4a1ca367-42c6-4968-bdfc-fd3504b7afa1",  # 参加验收并出具验收结论
    "07508894-334e-4aa5-8b42-da0da1d16f23",  # 6.1.1 服务期限起算（阶段分列的依据）
]
SEARCH_TERMS = ["后续服务", "服务人员", "技术交底", "施工配合", "验收", "现场服务", "服务期限"]


def main():
    with SessionLocal() as db:
        chapter = db.get(Chapter, CHAPTER_ID)
        assert chapter is not None and chapter.title == "后续服务人员安排"
        user = db.query(User).filter_by(account="alice").one()
        rows = (
            db.query(RequirementRevision)
            .filter_by(project_id=PROJECT_ID)
            .all()
        )
        term_counts = {term: len([r for r in rows if term in (r.quote or "")]) for term in SEARCH_TERMS}
        candidates = [
            {"id": str(r.id), "category": r.category, "mandatory": r.mandatory,
             "status": r.status, "quote": (r.quote or "")[:180]}
            for r in rows
            if r.status in ("candidate", "confirmed")
            and any(term in (r.quote or "") for term in ("技术交底", "施工配合", "竣工验收", "服务期限"))
        ]
        before = list(chapter.requirement_revision_ids or [])
        body = SimpleNamespace(
            title=None, objective=None, target_length=None,
            requirement_revision_ids=MAPPED, order_no=None,
        )
        chapter = cg.update_chapter(db, user, chapter, body)
        after = [str(x) for x in (chapter.requirement_revision_ids or [])]
        assert after == MAPPED, after

        mapped_rows = [
            {"id": str(db.get(RequirementRevision, UUID(rid)).id),
             "category": db.get(RequirementRevision, UUID(rid)).category,
             "mandatory": db.get(RequirementRevision, UUID(rid)).mandatory,
             "status": db.get(RequirementRevision, UUID(rid)).status,
             "quote": (db.get(RequirementRevision, UUID(rid)).quote or "")}
            for rid in MAPPED
        ]
        cross = {}
        for other in db.query(Chapter).filter_by(project_id=PROJECT_ID, archived=False).all():
            if other.id == chapter.id:
                continue
            shared = sorted(set(after) & {str(x) for x in (other.requirement_revision_ids or [])})
            if shared:
                cross[other.title] = shared

    result = {
        "correction_to_phase_a": (
            "Phase A 只按『后续服务』『服务人员』两个字面词检索，报告『本项目无相关要求』；该结论不准确。"
            "招标把同一义务写成『技术交底 / 施工配合 / 参加验收 / 服务期限』，本步骤按这些实际表述检索"
            "并完成 P04 映射。"
        ),
        "search_terms": term_counts,
        "candidate_requirements_pool": candidates,
        "mapped": mapped_rows,
        "mapped_count": len(mapped_rows),
        "before": before,
        "after": after,
        "cross_chapter_usage": cross,
        "note": "只写本地开发库（bid_poc）；通过产品自身的 update_chapter（P04 映射路径）写入，未改 requirements 本身。",
    }
    path = REVIEW / "phase-a-requirements-mapping.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("WROTE", path)


if __name__ == "__main__":
    main()
