"""D47: freeze candidate 1.5.36 and record its self-checks.

Read-only with respect to app/, the active root, earlier candidates and versions/.
Writes candidate-1.5.36.json (file hashes + content hash + routing + policy + assembly check).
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
VERSION = "1.5.36"
PARENT = "1.5.35"
TITLE = "勘察设计质量、进度、保密等保证措施"


def main():
    root = OUT / f"candidate-{VERSION}"
    parent_root = OUT / f"candidate-{PARENT}"
    root_1533 = Path("skills")

    skill = skills.load_skill(root=root)
    index = skills.file_index(skill)
    content_hash = skills.hash_file_index(index)
    parent_skill = skills.load_skill(root=parent_root)
    parent_hash = skills.hash_file_index(skills.file_index(parent_skill))
    root_hash = skills.hash_file_index(skills.file_index(skills.load_skill(root=root_1533)))

    assert skill["version"] == VERSION
    assert parent_hash == "25e771aba237179274a955bc94a3ad5e2d09df84703baa6b145a8adf42fb1f01"
    assert root_hash == "3be92fe6fb218ebc4444505edfc23ae1c535c62aeee31a26dfa494b45e646a52"

    chapter_files = {k: v for k, v in index.items() if k.startswith("chapters/")}
    parent_chapter_files = {
        k: v for k, v in skills.file_index(parent_skill).items() if k.startswith("chapters/")
    }
    assert chapter_files == parent_chapter_files, "chapter cards must be byte-identical to 1.5.35"

    guidance = skills.select_chapter_guidance(TITLE, skill=skill, section_key="content:7")
    assert guidance and guidance["key"] == "measures", guidance
    guidance_titles = cp._parse_recommended_structure(guidance["content"])

    chapter = SimpleNamespace(title=TITLE, section_key="content:7")
    assembled = cp._assemble(chapter, guidance_titles, [], set())
    titles = [item["title"] for item in assembled]
    topics = topic_coverage.expand_topics(TITLE)
    decorated = [cp._decorate_topic(topic, TITLE) for topic in topics]
    coverage = {
        topic: {
            name: any(topic_coverage.topic_covered(name, [title]) for title in titles)
            for name in [decorated[topics.index(topic)]]
        }
        for topic in topics
    }

    measure_card = (root / "water_design_v1/chapters/08-measures.md").read_text("utf-8")
    cards = "".join((root / "water_design_v1" / rel).read_text("utf-8") for rel in chapter_files)
    latin = sorted(set(re.findall(r"[A-Za-z]{2,}", cards)))
    measure_latin = sorted(set(re.findall(r"[A-Za-z]{2,}", measure_card)))
    project_names = [name for name in ("河南省水利勘测设计研究", "越西", "米易") if name in cards]

    policies = {key: entry.get("outline_policy") for key, entry in skill["chapters"].items()}
    result = {
        "root": str(root),
        "version": skill["version"],
        "content_hash": content_hash,
        "files": index,
        "file_count": len(index),
        "parent_version": PARENT,
        "parent_hash": parent_hash,
        "root_1.5.33_hash": root_hash,
        "business_accepted": False,
        "adopted": False,
        "basis": (
            "D47 chapter-7 closure: the measures card declares outline_policy: refine_only (same mechanism "
            "as the personnel card), so chapter_plan.build_sub_outline calls _merge_llm with "
            "allow_extra=False and the sub-outline LLM can add writing points to the six card sections but "
            "cannot append extra/near-duplicate sections. All chapters/*.md are byte-identical to 1.5.35; "
            "only manifest.yaml changed (version, description, and the one outline_policy line). "
            "Frozen candidate, not applied; root remains 1.5.33."
        ),
        "outline_policies": policies,
        "chapter_files_identical_to_1.5.35": chapter_files == parent_chapter_files,
        "routing": {
            "title": TITLE,
            "section_key": "content:7",
            "key": guidance["key"],
            "outline_policy": guidance.get("outline_policy"),
        },
        "topics": topics,
        "decorated_topics": decorated,
        "guidance_sections": guidance_titles,
        "assembled_sections": titles,
        "assembled_count": len(titles),
        "fallback_appended": any(t not in guidance_titles for t in titles),
        "decorated_topic_covered": coverage,
        "card_checks": {
            "measures_card_latin_tokens": measure_latin,
            "all_cards_latin_tokens": latin,
            "all_cards_latin_note": "pre-existing in 05-difficulty / 06-personnel; byte-identical to 1.5.35",
            "project_names": project_names,
        },
    }
    (OUT / f"candidate-{VERSION}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({k: result[k] for k in (
        "version", "content_hash", "file_count", "parent_hash", "root_1.5.33_hash",
        "outline_policies", "chapter_files_identical_to_1.5.35", "routing", "assembled_sections",
        "assembled_count", "fallback_appended", "decorated_topic_covered", "card_checks",
    )}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
