"""D46: regenerate chapter 7 (quality/schedule/secrecy) with the frozen 1.5.35 candidate.

Same recipe as D45's run_d45_chapter7.py (single real generation, as_of 2026-01-14,
style_defensive_rewrite off, sub-outline LLM left at its default).  Does not touch
backend/app, the active root (1.5.33), earlier candidates or the demo export job.
"""
from pathlib import Path
from uuid import UUID
from datetime import datetime
import hashlib
import json
import logging
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import Chapter, User
from app.llm import AnthropicCompatClient
from app.services import chapter_generation as cg, skills

OUT = Path("var/quality/s2-implementation-2026-10-29")
CHAPTER_ID = "58e76dd8-58d1-4f72-ad1d-55005a76ca94"
CANDIDATE = "1.5.35"


def main():
    logging.basicConfig(level=logging.INFO)
    candidate = json.loads((OUT / f"candidate-{CANDIDATE}.json").read_text("utf-8"))
    skill = skills.load_skill(root=Path(candidate["root"]))
    assert skill["content_hash"] == candidate["content_hash"]
    assert AnthropicCompatClient().model == "deepseek-v4.1-flash"
    assert settings.database_url.endswith("/bid_poc"), "Use the explicit local development database"
    settings.style_defensive_rewrite = False

    run = OUT / (f"d46-chapter7-{CANDIDATE.replace('.', '')}-"
                 + datetime.now().strftime("%Y%m%dT%H%M%S"))
    run.mkdir()
    diagnostics = run / "diagnostics"
    (run / "run-metadata.json").write_text(
        json.dumps(
            {
                "skill_version": CANDIDATE,
                "skill_hash": candidate["content_hash"],
                "chapter_id": CHAPTER_ID,
                "as_of": "2026-01-14",
                "model": AnthropicCompatClient().model,
                "style_defensive_rewrite": settings.style_defensive_rewrite,
                "sub_outline_llm": settings.sub_outline_llm,
                "professional_sectional_generation": settings.professional_sectional_generation,
                "program_hashes": {
                    name: hashlib.sha256(
                        (Path(__file__).resolve().parents[1] / "app/services" / name).read_bytes()
                    ).hexdigest()
                    for name in (
                        "chapter_generation.py",
                        "chapter_plan.py",
                        "chapter_repair.py",
                        "regional_indicators.py",
                        "style_lint.py",
                        "topic_coverage.py",
                        "skills.py",
                    )
                },
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print("START", run, flush=True)
    with SessionLocal() as db:
        user = db.query(User).filter_by(account="alice").one()
        chapter = db.get(Chapter, UUID(CHAPTER_ID))
        assert chapter is not None and not chapter.archived
        assert chapter.title == "勘察设计质量、进度、保密等保证措施"
        assert chapter.section_key == "content:7"
        guidance = skills.select_chapter_guidance(
            chapter.title, skill=skill, section_key=chapter.section_key
        )
        assert guidance and guidance["key"] == "measures", guidance
        result = cg.generate_chapter(
            db,
            user,
            chapter,
            as_of="2026-01-14",
            evaluation_skill_root=Path(candidate["root"]),
            diagnostic_dir=diagnostics,
        )
        db.commit()

    (run / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    revision = result["revision"]
    blocks = revision["blocks"]
    (run / "final.txt").write_text(
        "\n".join(cg._block_search_text(block) for block in blocks), encoding="utf-8"
    )
    raw = diagnostics / "model-output.json"
    if raw.exists():
        (run / "first-raw-output.json").write_text(raw.read_text("utf-8"), encoding="utf-8")
    summary = {
        "revision": revision["revision"],
        "revision_id": revision["id"],
        "block_count": len(blocks),
        "sub_outline": revision.get("sub_outline"),
        "headings": [b.get("text") for b in blocks if b.get("type") == "heading"],
        "char_count": sum(len(cg._block_search_text(b)) for b in blocks),
        "claim_count": len(revision.get("claims") or []),
        "issue_count": len(result.get("issues") or []),
        "issues": result.get("issues") or [],
        "open_questions": result.get("open_questions") or [],
        "warnings": result.get("warnings") or [],
        "usage": result.get("usage"),
        "skill_versions": result.get("skill_versions"),
    }
    (run / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("DONE", revision["revision"], revision["id"], "blocks", len(blocks), flush=True)


if __name__ == "__main__":
    main()
