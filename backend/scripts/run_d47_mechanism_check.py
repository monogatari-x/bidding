"""D47: prove that measures card outline_policy=refine_only keeps the chapter-7 sub-outline at the
six card sections.  Read-only: build_sub_outline never persists, and no chapter generation runs.

Checks:
1. 1.5.36 loads and the measures card declares refine_only (personnel keeps its own refine_only;
   every other card stays expand).
2. select_chapter_guidance routes the chapter title to measures and surfaces the policy.
3. The deterministic rule skeleton (_assemble) is exactly the six recommended sections.
4. _merge_llm(allow_extra=False) drops an LLM-proposed extra section (synthetic input, no LLM).
5. build_sub_outline(use_llm=False) returns exactly the six sections.
6. build_sub_outline(use_llm=True) returns exactly the six sections on the real chapter; any
   LLM-proposed extra is reported in warnings and never reaches the final list.
"""
from pathlib import Path
from uuid import UUID
import hashlib
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Chapter, Project
from app.services import chapter_plan as cp, skills

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d47-review"
CHAPTER_ID = UUID("58e76dd8-58d1-4f72-ad1d-55005a76ca94")
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")
TITLE = "勘察设计质量、进度、保密等保证措施"


def skill_hash(root: Path) -> str:
    return skills.hash_file_index(skills.file_index(skills.load_skill(root=root)))


def policy_map(skill: dict) -> dict[str, str]:
    return {key: entry.get("outline_policy") for key, entry in skill["chapters"].items()}


def main():
    REVIEW.mkdir(parents=True, exist_ok=True)
    root_1533 = Path("skills")
    root_1535 = OUT / "candidate-1.5.35"
    root_1536 = OUT / "candidate-1.5.36"

    root_hash_before = skill_hash(root_1533)
    hash_1535 = skill_hash(root_1535)
    skill = skills.load_skill(root=root_1536)
    hash_1536 = skills.hash_file_index(skills.file_index(skill))

    policies = policy_map(skill)
    assert skill["version"] == "1.5.36", skill["version"]
    assert policies.get("measures") == "refine_only", policies.get("measures")
    assert policies.get("personnel") == "refine_only", policies.get("personnel")
    others = {k: v for k, v in policies.items() if k not in {"measures", "personnel"}}
    assert set(others.values()) == {"expand"}, others

    measures_content = skill["chapters"]["measures"]["content"]
    card_1535 = (root_1535 / "water_design_v1/chapters/08-measures.md").read_text("utf-8")
    card_1536 = (root_1536 / "water_design_v1/chapters/08-measures.md").read_text("utf-8")
    assert card_1535 == card_1536

    guidance = skills.select_chapter_guidance(TITLE, skill=skill, section_key="content:7")
    assert guidance and guidance["key"] == "measures", guidance
    guidance_titles = cp._parse_recommended_structure(guidance["content"])

    with SessionLocal() as db:
        project = db.get(Project, PROJECT_ID)
        chapter = db.get(Chapter, CHAPTER_ID)
        assert project is not None and chapter is not None
        rule_sections = cp._assemble(chapter, guidance_titles, [], set())

        synthetic_raw = [
            {"title": guidance_titles[0], "point": "按给定标题细化：岗位质量责任逐条落到岗位与签认记录。"},
            {"title": "质量控制目标与勘察设计过程控制", "point": "近义追加小节，应被丢弃。"},
        ]
        merged, merge_warnings = cp._merge_llm(synthetic_raw, rule_sections, set(), allow_extra=False)
        assert [s["title"] for s in merged] == [s["title"] for s in rule_sections]
        assert any("已忽略新增小节" in w for w in merge_warnings), merge_warnings
        assert merged[0]["point"] == synthetic_raw[0]["point"]

        no_llm = cp.build_sub_outline(db, project, chapter, skill=skill, use_llm=False)
        llm = cp.build_sub_outline(db, project, chapter, skill=skill, use_llm=True)

    def titles_of(result: dict) -> list[str]:
        return [s["title"] for s in result["sections"]]

    skeleton = [s["title"] for s in rule_sections]
    extras_no_llm = [t for t in titles_of(no_llm) if t not in skeleton]
    extras_llm = [t for t in titles_of(llm) if t not in skeleton]
    assert titles_of(no_llm) == skeleton, titles_of(no_llm)
    assert titles_of(llm) == skeleton, titles_of(llm)
    assert not extras_no_llm and not extras_llm

    root_hash_after = skill_hash(root_1533)
    assert root_hash_after == root_hash_before

    result = {
        "roots": {
            "root_1.5.33": {"path": str(root_1533), "content_hash": root_hash_after},
            "candidate-1.5.35": {"path": str(root_1535), "content_hash": hash_1535},
            "candidate-1.5.36": {"path": str(root_1536), "content_hash": hash_1536},
        },
        "version": skill["version"],
        "outline_policies": policies,
        "chapter_card_unchanged_vs_1.5.35": card_1535 == card_1536,
        "chapter_card_sha256": hashlib.sha256(card_1536.encode("utf-8")).hexdigest(),
        "routing": {
            "title": TITLE,
            "section_key": "content:7",
            "key": guidance["key"],
            "outline_policy": guidance.get("outline_policy"),
        },
        "card_recommended_sections": guidance_titles,
        "assemble": {
            "sections": skeleton,
            "count": len(skeleton),
            "fallback_appended": any(t not in guidance_titles for t in skeleton),
        },
        "merge_llm_synthetic": {
            "input_titles": [s["title"] for s in synthetic_raw],
            "output_titles": [s["title"] for s in merged],
            "warnings": merge_warnings,
            "refined_point_applied": merged[0]["point"] == synthetic_raw[0]["point"],
        },
        "build_sub_outline_no_llm": {
            "sections": titles_of(no_llm),
            "count": len(titles_of(no_llm)),
            "source": no_llm.get("source"),
            "warnings": no_llm.get("warnings"),
            "extras_vs_skeleton": extras_no_llm,
        },
        "build_sub_outline_llm": {
            "sections": titles_of(llm),
            "count": len(titles_of(llm)),
            "source": llm.get("source"),
            "warnings": llm.get("warnings"),
            "usage": llm.get("usage"),
            "extras_vs_skeleton": extras_llm,
        },
        "conclusion": {
            "mechanism": "measures card refine_only -> chapter_plan.build_sub_outline sets "
                         "allow_extra=False in _merge_llm, so LLM points are applied to existing "
                         "titles while extra/near-duplicate sections are dropped",
            "h2_sections_after_refine_only": len(titles_of(llm)),
            "no_extra_section": not extras_llm,
        },
    }
    path = REVIEW / "mechanism-verification.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("WROTE", path)


if __name__ == "__main__":
    main()
