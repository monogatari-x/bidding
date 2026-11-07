"""D48: mechanism check for candidate 1.5.37 (difficulty card) before freezing.

Read-only with respect to app/, the active root and earlier candidates.  No chapter generation runs;
the only LLM call is the normal sub-outline enhancement (one small call), same as D47's check #6.

Checks:
1. 1.5.37 loads with 9 chapter cards; difficulty/measures/personnel are refine_only, others expand.
2. Routing for every active chapter title of the project is identical between 1.5.36 and 1.5.37
   (same guidance key for each title), so only the difficulty chapter's policy changes.
3. The difficulty card parses to exactly six recommended sections, the sixth being the data-gap /
   dynamic-review section (no suggestions section, which belongs to a separate outlined chapter).
4. _assemble on the real chapter yields exactly those six titles, no topic fallback, and no title is
   rewritten by the other-chapter title guard.
5. Topic coverage: both expanded topics ("勘察设计工作重点", "难点分析") are covered by the six titles.
6. _merge_llm(allow_extra=False) drops a near-duplicate extra section and still applies LLM points.
7. build_sub_outline(use_llm=False) returns exactly six sections.
8. build_sub_outline(use_llm=True) returns exactly six sections on the real chapter; any LLM-proposed
   extra is reported in warnings and never reaches the final list.
9. Root 1.5.36 hash is unchanged after the checks.
"""
from pathlib import Path
from uuid import UUID
import hashlib
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Chapter, Project
from app.services import chapter_plan as cp, skills, topic_coverage

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d48-review"
CHAPTER_ID = UUID("fc8c961e-9f4a-44c1-b82e-6745efe34431")
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")
TITLE = "勘察设计工作重点、难点分析"
VERSION = "1.5.37"
PARENT = "1.5.36"


def skill_hash(root: Path) -> str:
    return skills.hash_file_index(skills.file_index(skills.load_skill(root=root)))


def policy_map(skill: dict) -> dict[str, str]:
    return {key: entry.get("outline_policy") for key, entry in skill["chapters"].items()}


def main():
    REVIEW.mkdir(parents=True, exist_ok=True)
    root_active = Path("skills")
    parent_root = OUT / f"candidate-{PARENT}"
    root = OUT / f"candidate-{VERSION}"

    root_hash_before = skill_hash(root_active)
    parent_hash = skill_hash(parent_root)
    skill = skills.load_skill(root=root)
    candidate_hash = skills.hash_file_index(skills.file_index(skill))
    parent_skill = skills.load_skill(root=parent_root)

    assert skill["version"] == VERSION, skill["version"]
    assert len(skill["chapters"]) == 9, len(skill["chapters"])
    policies = policy_map(skill)
    assert policies.get("difficulty") == "refine_only", policies.get("difficulty")
    assert policies.get("measures") == "refine_only", policies.get("measures")
    assert policies.get("personnel") == "refine_only", policies.get("personnel")
    others = {k: v for k, v in policies.items() if k not in {"difficulty", "measures", "personnel"}}
    assert set(others.values()) == {"expand"}, others

    with SessionLocal() as db:
        project = db.get(Project, PROJECT_ID)
        chapter = db.get(Chapter, CHAPTER_ID)
        assert chapter is not None and chapter.title == TITLE and not chapter.archived
        roots = (
            db.query(Chapter)
            .filter_by(project_id=PROJECT_ID, archived=False)
            .order_by(Chapter.order_no)
            .all()
        )
        routing = {}
        for row in roots:
            before = skills.select_chapter_guidance(row.title, skill=parent_skill, section_key=row.section_key)
            after = skills.select_chapter_guidance(row.title, skill=skill, section_key=row.section_key)
            routing[row.title] = {
                "section_key": row.section_key,
                "key_1.5.36": before and before.get("key"),
                "key_1.5.37": after and after.get("key"),
                "policy_1.5.36": before and before.get("outline_policy"),
                "policy_1.5.37": after and after.get("outline_policy"),
            }
        assert all(v["key_1.5.36"] == v["key_1.5.37"] for v in routing.values()), routing

        guidance = skills.select_chapter_guidance(TITLE, skill=skill, section_key=chapter.section_key)
        assert guidance and guidance["key"] == "difficulty", guidance
        assert guidance.get("outline_policy") == "refine_only"
        card_titles = cp._parse_recommended_structure(guidance["content"])

        forbidden_titles = cp._other_root_titles(db, project.id, chapter.id)
        forbidden = {cp._normalize_title(t) for t in forbidden_titles}
        rule_sections = cp._assemble(chapter, card_titles, [], forbidden)
        skeleton = [s["title"] for s in rule_sections]

        synthetic_raw = [
            {"title": card_titles[0], "point": "按给定标题细化：只写本专业重点与难点，不写比选过程。"},
            {"title": "重点、难点识别与分析方法", "point": "近义追加小节，应被丢弃。"},
            {"title": "对本工程勘察设计的合理化建议工作", "point": "与其他一级章节重名的追加小节，应被丢弃。"},
        ]
        merged, merge_warnings = cp._merge_llm(synthetic_raw, rule_sections, forbidden, allow_extra=False)

        no_llm = cp.build_sub_outline(db, project, chapter, skill=skill, use_llm=False)
        llm = cp.build_sub_outline(db, project, chapter, skill=skill, use_llm=True)

    root_hash_after = skill_hash(root_active)
    assert root_hash_after == root_hash_before

    def titles_of(result: dict) -> list[str]:
        return [s["title"] for s in result["sections"]]

    assert card_titles == [
        "测绘工作重点、难点",
        "勘察工作重点、难点",
        "设计工作重点、难点",
        "重点、难点识别与分析",
        "重点、难点应对对策",
        "资料缺口与重点、难点的动态复核",
    ], card_titles
    assert skeleton == card_titles, skeleton
    assert [s["title"] for s in merged] == card_titles, [s["title"] for s in merged]
    assert any("已忽略新增小节" in w for w in merge_warnings), merge_warnings
    assert merged[0]["point"] == synthetic_raw[0]["point"]
    assert titles_of(no_llm) == card_titles, titles_of(no_llm)
    assert titles_of(llm) == card_titles, titles_of(llm)

    topics = topic_coverage.expand_topics(TITLE)
    topic_check = {
        topic: {
            "covered": topic_coverage.topic_covered(topic, skeleton),
            "by": [t for t in skeleton if topic_coverage.topic_covered(topic, [t])],
        }
        for topic in topics
    }
    assert all(v["covered"] for v in topic_check.values()), topic_check

    card_rel = "water_design_v1/chapters/05-difficulty.md"
    card = (root / card_rel).read_text("utf-8")
    parent_card = (parent_root / card_rel).read_text("utf-8")
    card_index = {k: v for k, v in skills.file_index(skill).items() if k.startswith("chapters/")}
    parent_index = {k: v for k, v in skills.file_index(parent_skill).items() if k.startswith("chapters/")}
    changed_cards = sorted(k for k in card_index if card_index[k] != parent_index.get(k))
    identical_cards = sorted(k for k in card_index if card_index[k] == parent_index.get(k))
    latin = sorted(set(re.findall(r"[A-Za-z]{2,}", card)))
    project_names = [name for name in ("河南省水利勘测设计研究", "越西", "米易") if name in card]

    result = {
        "roots": {
            "active": {"path": str(root_active), "version": "1.5.36", "content_hash": root_hash_after},
            "candidate-1.5.36": {"path": str(parent_root), "content_hash": parent_hash},
            "candidate-1.5.37": {"path": str(root), "content_hash": candidate_hash},
        },
        "version": skill["version"],
        "chapter_card_count": len(skill["chapters"]),
        "outline_policies": policies,
        "routing_unchanged": all(v["key_1.5.36"] == v["key_1.5.37"] for v in routing.values()),
        "routing": routing,
        "routing_note": (
            "Guidance key (which card a chapter title routes to) is identical for all ten active chapters; "
            "the only routing-visible change is the difficulty entry's policy, expand -> refine_only."
        ),
        "card_recommended_sections": card_titles,
        "assemble": {
            "sections": skeleton,
            "count": len(skeleton),
            "fallback_appended": any(t not in card_titles for t in skeleton),
            "renamed_by_other_chapter_guard": [t for t in skeleton if cp._normalize_title(t) not in
                                               {cp._normalize_title(c) for c in card_titles}],
        },
        "topic_coverage": topic_check,
        "merge_llm_synthetic": {
            "input_titles": [s["title"] for s in synthetic_raw],
            "output_titles": [s["title"] for s in merged],
            "warnings": merge_warnings,
            "refined_point_applied": merged[0]["point"] == synthetic_raw[0]["point"],
        },
        "build_sub_outline_no_llm": {
            "sections": titles_of(no_llm), "count": len(titles_of(no_llm)),
            "source": no_llm.get("source"), "warnings": no_llm.get("warnings"),
            "points": [s["point"] for s in no_llm["sections"]],
        },
        "build_sub_outline_llm": {
            "sections": titles_of(llm), "count": len(titles_of(llm)),
            "source": llm.get("source"), "warnings": llm.get("warnings"),
            "usage": llm.get("usage"),
            "points": [s["point"] for s in llm["sections"]],
        },
        "cards": {
            "changed_vs_1.5.36": changed_cards,
            "identical_to_1.5.36": identical_cards,
            "difficulty_card_sha256": hashlib.sha256(card.encode("utf-8")).hexdigest(),
            "difficulty_card_sha256_1.5.36": hashlib.sha256(parent_card.encode("utf-8")).hexdigest(),
            "difficulty_card_latin_tokens": latin,
            "project_names_in_card": project_names,
        },
        "conclusion": {
            "mechanism": "difficulty card refine_only -> build_sub_outline calls _merge_llm(allow_extra=False); "
                         "LLM points are applied to existing titles, extra/near-duplicate sections are dropped",
            "h2_sections_after_refine_only": len(titles_of(llm)),
            "no_extra_section": titles_of(llm) == card_titles,
        },
    }
    path = REVIEW / "mechanism-verification-1.5.37.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in (
        "version", "chapter_card_count", "outline_policies", "routing_unchanged",
        "card_recommended_sections", "assemble", "topic_coverage", "merge_llm_synthetic",
        "build_sub_outline_no_llm", "build_sub_outline_llm", "cards", "conclusion", "roots",
    )}, ensure_ascii=False, indent=2))
    print("WROTE", path)


if __name__ == "__main__":
    main()
