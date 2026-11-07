"""D46: freeze candidate 1.5.35 and prove the card-level fix removes the fallback section.

Read-only with respect to app/, the active root, earlier candidates and versions/.
Writes candidate-1.5.35.json (file hashes + content hash + routing + assembly check).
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
VERSION = "1.5.35"
TITLE = "勘察设计质量、进度、保密等保证措施"


def main():
    root = OUT / f"candidate-{VERSION}"
    skill = skills.load_skill(root=root)
    index = skills.file_index(skill)
    content_hash = skills.hash_file_index(index)

    routing = {}
    for title, expected in (
        (TITLE, "measures"),
        ("质量保证措施", "quality"),
        ("进度保证措施", "schedule"),
        ("保密保证措施", "secrecy"),
        ("拟投入的勘察设计人员", "personnel"),
        ("工程概况", "overview"),
    ):
        guidance = skills.select_chapter_guidance(title, skill=skill)
        routing[title] = (guidance or {}).get("key")
        assert routing[title] == expected, (title, routing[title], expected)

    guidance_titles = cp._parse_recommended_structure(
        skills.select_chapter_guidance(TITLE, skill=skill)["content"]
    )
    chapter = SimpleNamespace(title=TITLE, section_key="content:7")
    assembled = cp._assemble(chapter, guidance_titles, [], set())
    titles = [item["title"] for item in assembled]
    topics = topic_coverage.expand_topics(TITLE)
    decorated = [cp._decorate_topic(topic, TITLE) for topic in topics]
    coverage = {
        topic: {
            decorated_name: any(
                topic_coverage.topic_covered(decorated_name, [title]) for title in titles
            )
            for decorated_name in [decorated[topics.index(topic)]]
        }
        for topic in topics
    }

    card = (root / "water_design_v1/chapters/08-measures.md").read_text("utf-8")
    latin = sorted(set(re.findall(r"[A-Za-z]{2,}", card)))
    project_names = [name for name in ("河南省水利勘测设计研究", "越西", "米易") if name in card]

    result = {
        "root": str(root),
        "version": skill["version"],
        "content_hash": content_hash,
        "files": index,
        "parent_version": "1.5.34",
        "parent_hash": "f15082c07392145f946a56503b73e3f15fc090328da2cb8387d458351000ef60",
        "business_accepted": False,
        "adopted": False,
        "basis": (
            "D46 chapter-7 fallback fix at card level: 1.5.34's combined card produced six sections whose "
            "titles did not match the three decorated topics, so chapter_plan._assemble appended a seventh "
            "bootstrap section (勘察设计质量保证措施) with scheme-comparison content. Renames three section "
            "titles to match the decorated topics (勘察设计质量保证体系与岗位质量责任 / 进度保证措施与动态纠偏 / "
            "保密保证措施与涉密载体控制), adds a scope note excluding scheme comparison and safety advice, "
            "and one generic controlled-area/controlled-device secrecy point. Frozen candidate, not applied; "
            "root remains 1.5.33."
        ),
        "routing": routing,
        "topics": topics,
        "decorated_topics": decorated,
        "guidance_sections": guidance_titles,
        "assembled_sections": titles,
        "assembled_section_points": [item["point"] for item in assembled],
        "fallback_appended": any(t not in guidance_titles for t in titles),
        "assembled_count": len(titles),
        "decorated_topic_covered": coverage,
        "card_checks": {"latin_tokens": latin, "project_names": project_names},
    }
    (OUT / f"candidate-{VERSION}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({k: result[k] for k in (
        "version", "content_hash", "parent_version", "parent_hash",
        "routing", "topics", "decorated_topics", "assembled_sections",
        "fallback_appended", "assembled_count", "decorated_topic_covered", "card_checks",
    )}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
