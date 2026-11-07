"""D48: freeze candidate 1.5.37 and record its self-checks.

Read-only with respect to app/, the active root, earlier candidates and versions/.
Writes candidate-1.5.37.json (file hashes + content hash + routing + policy + assembly check).
"""
from pathlib import Path
from types import SimpleNamespace
import hashlib
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import chapter_plan as cp, skills, topic_coverage

OUT = Path("var/quality/s2-implementation-2026-10-29")
VERSION = "1.5.37"
PARENT = "1.5.36"
TITLE = "勘察设计工作重点、难点分析"
CARD = "water_design_v1/chapters/05-difficulty.md"


def main():
    root = OUT / f"candidate-{VERSION}"
    parent_root = OUT / f"candidate-{PARENT}"
    active_root = Path("skills")

    skill = skills.load_skill(root=root)
    index = skills.file_index(skill)
    content_hash = skills.hash_file_index(index)
    parent_skill = skills.load_skill(root=parent_root)
    parent_index = skills.file_index(parent_skill)
    parent_hash = skills.hash_file_index(parent_index)
    active_hash = skills.hash_file_index(skills.file_index(skills.load_skill(root=active_root)))

    assert skill["version"] == VERSION
    assert parent_hash == "045827babce37b976997fc8b2c15e221d0a1cd43bb6635fd8288d92f0117a2fe"
    assert active_hash == parent_hash, "active root must still be 1.5.36"
    assert len(skill["chapters"]) == 9

    card_files = {k: v for k, v in index.items() if k.startswith("chapters/")}
    parent_card_files = {k: v for k, v in parent_index.items() if k.startswith("chapters/")}
    changed_cards = sorted(k for k in card_files if card_files[k] != parent_card_files.get(k))
    identical_cards = sorted(k for k in card_files if card_files[k] == parent_card_files.get(k))
    assert changed_cards == ["chapters/05-difficulty.md"], changed_cards

    guidance = skills.select_chapter_guidance(TITLE, skill=skill, section_key="content:9")
    assert guidance and guidance["key"] == "difficulty", guidance
    assert guidance.get("outline_policy") == "refine_only"
    guidance_titles = cp._parse_recommended_structure(guidance["content"])

    chapter = SimpleNamespace(title=TITLE, section_key="content:9")
    assembled = cp._assemble(chapter, guidance_titles, [], set())
    titles = [item["title"] for item in assembled]
    topics = topic_coverage.expand_topics(TITLE)
    topic_check = {
        topic: {
            "covered": topic_coverage.topic_covered(topic, titles),
            "by": [t for t in titles if topic_coverage.topic_covered(topic, [t])],
        }
        for topic in topics
    }

    card = (root / CARD).read_text("utf-8")
    parent_card = (parent_root / CARD).read_text("utf-8")
    latin = sorted(set(re.findall(r"[A-Za-z]{2,}", card)))
    project_names = [name for name in ("河南省水利勘测设计研究", "越西", "米易") if name in card]

    policies = {key: entry.get("outline_policy") for key, entry in skill["chapters"].items()}
    result = {
        "root": str(root),
        "version": skill["version"],
        "content_hash": content_hash,
        "files": index,
        "file_count": len(index),
        "parent_version": PARENT,
        "parent_hash": parent_hash,
        "active_root_hash": active_hash,
        "business_accepted": False,
        "adopted": False,
        "basis": (
            "D48 chapter-8 closure. (1) difficulty card declares outline_policy: refine_only, matching "
            "measures and personnel, so the sub-outline cannot append extra/near-duplicate sections "
            "(the earlier revision had a redundant '重点、难点识别与分析方法' seventh section). "
            "(2) The sixth recommended section changes from a rationalisation-suggestions section (which "
            "duplicated a separately outlined suggestions chapter and was rewritten by the other-chapter "
            "title guard into '...工作', with a default writing point that drifted into scheme comparison) "
            "to '资料缺口与重点、难点的动态复核'. The card adds a key-point/difficulty distinction, a "
            "cross-chapter boundary (identify and point, never restate scheme/measures/safety chapters) and "
            "per-section writing boundaries. All other chapter cards are byte-identical to 1.5.36. Frozen "
            "candidate, not applied; active root remains 1.5.36."
        ),
        "outline_policies": policies,
        "changed_chapter_cards_vs_1.5.36": changed_cards,
        "identical_chapter_cards_vs_1.5.36": identical_cards,
        "routing": {
            "title": TITLE,
            "section_key": "content:9",
            "key": guidance["key"],
            "outline_policy": guidance.get("outline_policy"),
        },
        "topics": topics,
        "guidance_sections": guidance_titles,
        "assembled_sections": titles,
        "assembled_count": len(titles),
        "fallback_appended": any(t not in guidance_titles for t in titles),
        "renamed_by_other_chapter_guard": [t for t in titles if cp._normalize_title(t) not in
                                           {cp._normalize_title(c) for c in guidance_titles}],
        "topic_coverage": topic_check,
        "card_checks": {
            "difficulty_card_sha256": hashlib.sha256(card.encode("utf-8")).hexdigest(),
            "difficulty_card_sha256_1.5.36": hashlib.sha256(parent_card.encode("utf-8")).hexdigest(),
            "difficulty_card_latin_tokens": latin,
            "project_names": project_names,
        },
    }
    (OUT / f"candidate-{VERSION}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({k: result[k] for k in (
        "version", "content_hash", "file_count", "parent_hash", "active_root_hash",
        "outline_policies", "changed_chapter_cards_vs_1.5.36", "routing", "guidance_sections",
        "assembled_sections", "assembled_count", "fallback_appended", "renamed_by_other_chapter_guard",
        "topic_coverage", "card_checks",
    )}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
