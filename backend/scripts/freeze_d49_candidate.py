"""D49: freeze candidate 1.5.38 (chapter 9 rationalisation-suggestions card) and record self-checks.

Read-only with respect to app/, the active root, earlier candidates and versions/.
Writes candidate-1.5.38.json: full file hash index, content hash, per-file diff against 1.5.37,
routing before/after for every active chapter title, policy map, assembly check, topic coverage,
and pointers to the test_d14 and mechanism-check evidence.
"""
from pathlib import Path
from types import SimpleNamespace
import hashlib
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Chapter, Project
from app.services import chapter_plan as cp, skills, topic_coverage

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d49-review"
VERSION = "1.5.38"
PARENT = "1.5.37"
PARENT_HASH = "12ae3e9e992062b487dc74901030b8a4e1355fa0e7ce7b6dae3535803135e7b4"
TITLE = "对本工程勘察设计的合理化建议"
CARD = "water_design_v1/chapters/09-suggestions.md"
PROJECT_ID = "8e4b86dc-af19-460d-af71-a2fa41c3d371"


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
    assert parent_hash == PARENT_HASH, parent_hash
    assert active_hash == PARENT_HASH, "active root must still be 1.5.37"
    assert len(skill["chapters"]) == 10
    assert len(parent_skill["chapters"]) == 9

    changed_files = sorted(k for k in index if index[k] != parent_index.get(k))
    identical_files = sorted(k for k in index if index[k] == parent_index.get(k))
    added_files = sorted(k for k in index if k not in parent_index)
    assert changed_files == ["chapters/09-suggestions.md", "manifest.yaml"], changed_files
    assert added_files == ["chapters/09-suggestions.md"], added_files

    card_files = {k: v for k, v in index.items() if k.startswith("chapters/")}
    parent_card_files = {k: v for k, v in parent_index.items() if k.startswith("chapters/")}
    changed_cards = sorted(k for k in card_files if card_files[k] != parent_card_files.get(k))
    identical_cards = sorted(k for k in card_files if card_files[k] == parent_card_files.get(k))
    assert changed_cards == ["chapters/09-suggestions.md"], changed_cards

    parent_kw = {key: list(entry.get("keywords") or []) for key, entry in parent_skill["chapters"].items()}
    now_kw = {key: list(entry.get("keywords") or []) for key, entry in skill["chapters"].items()}
    keyword_diff = {
        key: {"removed": sorted(set(parent_kw.get(key, [])) - set(now_kw.get(key, []))),
              "added": sorted(set(now_kw.get(key, [])) - set(parent_kw.get(key, [])))}
        for key in sorted(set(parent_kw) | set(now_kw))
        if sorted(set(parent_kw.get(key, [])) - set(now_kw.get(key, [])))
        or sorted(set(now_kw.get(key, [])) - set(parent_kw.get(key, [])))
    }
    assert keyword_diff == {"difficulty": {"removed": ["合理化建议"], "added": []},
                            "suggestions": {"removed": [],
                                            "added": sorted(["合理化建议", "优化建议", "改进建议",
                                                             "建议措施", "优化意见"])}}, keyword_diff

    policies = {key: entry.get("outline_policy") for key, entry in skill["chapters"].items()}
    assert policies["suggestions"] == "refine_only"

    guidance = skills.select_chapter_guidance(TITLE, skill=skill, section_key="content:10")
    assert guidance and guidance["key"] == "suggestions", guidance and guidance.get("key")
    assert guidance.get("outline_policy") == "refine_only"
    guidance_titles = cp._parse_recommended_structure(guidance["content"])

    chapter = SimpleNamespace(title=TITLE, section_key="content:10")
    assembled = cp._assemble(chapter, guidance_titles, [], set())
    titles = [item["title"] for item in assembled]
    assert titles == guidance_titles, titles

    topics = topic_coverage.expand_topics(TITLE)
    coverage = topic_coverage.check_coverage(
        [{"type": "heading", "level": 2, "text": t} for t in titles], TITLE
    )
    assert coverage["multi"] is False and coverage["missing"] == []

    routing = {}
    parent_guidance_by_title = {}
    with SessionLocal() as db:
        project = db.get(Project, __import__("uuid").UUID(PROJECT_ID))
        rows = (db.query(Chapter).filter_by(project_id=project.id, archived=False)
                .order_by(Chapter.order_no).all())
        assert len(rows) == 10
        for row in rows:
            before = skills.select_chapter_guidance(row.title, skill=parent_skill,
                                                    section_key=row.section_key)
            after = skills.select_chapter_guidance(row.title, skill=skill,
                                                   section_key=row.section_key)
            routing[row.title] = {
                "order_no": row.order_no,
                "section_key": row.section_key,
                "key_1.5.37": before and before.get("key"),
                "key_1.5.38": after and after.get("key"),
                "policy_1.5.37": before and before.get("outline_policy"),
                "policy_1.5.38": after and after.get("outline_policy"),
            }
            parent_guidance_by_title[row.title] = before and before.get("key")
    changed_routing = {t: r for t, r in routing.items()
                       if (r["key_1.5.37"], r["policy_1.5.37"]) != (r["key_1.5.38"], r["policy_1.5.38"])}
    assert list(changed_routing) == [TITLE], changed_routing
    assert changed_routing[TITLE]["key_1.5.38"] == "suggestions"

    card = (root / CARD).read_text("utf-8")
    latin = sorted(set(re.findall(r"[A-Za-z]{2,}", card)))
    project_names = [name for name in ("河南省水利勘测设计研究", "越西", "米易") if name in card]

    result = {
        "root": str(root),
        "version": skill["version"],
        "content_hash": content_hash,
        "files": index,
        "file_count": len(index),
        "parent_version": PARENT,
        "parent_hash": parent_hash,
        "active_root_hash": active_hash,
        "active_root_unchanged": active_hash == PARENT_HASH,
        "business_accepted": False,
        "adopted": False,
        "basis": (
            "D49 chapter-9 closure (此前写作 D49 任务书预期的 1.5.38). (1) 新增 chapters/09-suggestions.md: "
            "固定六个二级结构（依据与筛选原则 / 基础资料与勘测成果衔接 / 测绘与勘察 / 设计方案与专业协同 / "
            "工期与投资控制 / 实施条件与预期效益），每条建议按“问题或依据—具体建议—预期效益或归属”三要素写；"
            "对方案、保证措施、难点、安全四类相邻章节写正向分工；边界禁止改变招标范围、替发包人作决定，"
            "禁止编造效益数值与规范引用。 (2) 新卡登记在章节表末尾、outline_policy: refine_only，"
            "子大纲只能细化不能追加近义小节（追加位置放末尾以保持 scoring:N 位置兜底索引不变）。 "
            "(3) difficulty 卡关键词移除“合理化建议”——它原本命中章标题（得分 5）把本章路由到重难点卡，"
            "导致正文写成重点难点；其余九个一级章节的路由与策略与 1.5.37 完全一致。 "
            "其余九个章节卡与 1.5.37 逐字节相同。冻结候选，未 apply，活动根仍为 1.5.37。"
        ),
        "outline_policies": policies,
        "changed_files_vs_1.5.37": changed_files,
        "added_files_vs_1.5.37": added_files,
        "identical_file_count": len(identical_files),
        "changed_chapter_cards_vs_1.5.37": changed_cards,
        "identical_chapter_cards_vs_1.5.37": identical_cards,
        "keyword_diff_vs_1.5.37": keyword_diff,
        "routing": {
            "title": TITLE,
            "section_key": "content:10",
            "key": guidance["key"],
            "outline_policy": guidance.get("outline_policy"),
        },
        "routing_all_chapters": routing,
        "routing_changed_chapters": list(changed_routing),
        "routing_unchanged_count": len(routing) - len(changed_routing),
        "topics": topics,
        "topic_coverage": {
            "multi": coverage["multi"],
            "covered": coverage["covered"],
            "missing": coverage["missing"],
            "rule": "单主题标题（len(topics)<2）不触发逐主题覆盖要求",
        },
        "guidance_sections": guidance_titles,
        "assembled_sections": titles,
        "assembled_count": len(titles),
        "fallback_appended": any(t not in guidance_titles for t in titles),
        "renamed_by_other_chapter_guard": [t for t in titles if cp._normalize_title(t) not in
                                           {cp._normalize_title(c) for c in guidance_titles}],
        "card_checks": {
            "suggestions_card_sha256": hashlib.sha256(card.encode("utf-8")).hexdigest(),
            "suggestions_card_latin_tokens": latin,
            "project_names": project_names,
            "three_elements_present": all(w in card for w in ("问题或依据", "具体建议", "预期效益或归属")),
            "division_of_work_sections": [
                line[2:].strip() for line in card.splitlines()
                if line.startswith("- ") and "章" in line
            ],
        },
        "evidence": {
            "test_d14_baseline_1.5.37": "d49-review/test-d14-baseline-1.5.37.log",
            "test_d14_candidate_1.5.38": "d49-review/test-d14-candidate-1.5.38.log",
            "test_d14_negative_control_vs_root": "d49-review/test-d14-updated-assertions-vs-root-1.5.37.log",
            "mechanism_check": "d49-review/mechanism-verification-1.5.38.json",
            "test_d14_update": "backend/tests/test_d14_skills.py: chapter count 9→10 and "
                               "expected mapping adds \"对本工程勘察设计的合理化建议\": \"suggestions\"",
        },
    }
    (OUT / f"candidate-{VERSION}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({k: result[k] for k in (
        "version", "content_hash", "file_count", "parent_hash", "active_root_hash",
        "active_root_unchanged", "outline_policies", "changed_files_vs_1.5.37",
        "added_files_vs_1.5.37", "changed_chapter_cards_vs_1.5.37",
        "identical_chapter_cards_vs_1.5.37", "keyword_diff_vs_1.5.37", "routing",
        "routing_changed_chapters", "routing_unchanged_count", "topic_coverage",
        "guidance_sections", "assembled_sections", "assembled_count", "fallback_appended",
        "renamed_by_other_chapter_guard", "card_checks",
    )}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
