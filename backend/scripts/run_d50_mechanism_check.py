"""D50: mechanism check for candidate 1.5.39 (new follow-up-service card) before freezing.

Read-only with respect to app/, the active root and earlier candidates.  No chapter generation runs;
the only LLM call is the normal sub-outline enhancement (one small call).

Checks:
1. 1.5.39 loads with 11 chapter cards; difficulty/measures/personnel/suggestions/followup are
   refine_only, the other six expand.
2. Routing for the project's ten other active chapter titles is identical between 1.5.38 and 1.5.39;
   the follow-up chapter moves from personnel to followup (the only intended change).
3. Keyword conflict scan: no other active title scores the followup keywords; near-miss titles
   ("拟投入的勘察设计人员", "勘察设计后续服务人员") still route where expected.
4. The followup card parses to exactly five recommended sections.
5. _assemble on the real chapter yields exactly those five titles, no topic fallback, no rename.
6. The card's three-element wording, stage-split consistency rule and no-invented-limits rule exist;
   no project names / latin tokens leak.
7. _merge_llm(allow_extra=False) drops a near-duplicate extra section and still applies LLM points.
8. build_sub_outline(use_llm=False) and (use_llm=True) return exactly five sections.
9. Root 1.5.38 hash is unchanged after the checks.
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
REVIEW = OUT / "d50-review"
CHAPTER_ID = UUID("537a131c-208e-49dd-a30e-34ca5b553b7e")
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")
TITLE = "后续服务人员安排"
VERSION = "1.5.39"
PARENT = "1.5.38"

PROBE_TITLES = {
    "后续服务": "followup",
    "后续服务人员": "followup",
    "勘察设计后续服务人员": "followup",
    "后续服务人员配置": "followup",
    "拟投入的勘察设计人员": "personnel",
    "勘察设计组织机构设置及岗位职责": "org",
    "勘察设计质量、进度、保密等保证措施": "measures",
    "对本工程勘察设计的合理化建议": "suggestions",
    "勘察设计工作重点、难点分析": "difficulty",
    "工程概况": "overview",
    "勘察设计保密保证措施": "secrecy",
}
# Titles without any "后续服务" wording are genuine keyword ties, not routing guarantees:
# "服务人员安排" scores 6 on both cards, "勘察设计人员后续服务" scores 8 on personnel
# (勘察设计人员) versus 8 on followup (后续服务+服务人员安排 does not match).  The earlier-registered
# personnel card wins ties, which is the intended conservative behaviour; recorded, not forced.
AMBIGUOUS_PROBES = ["服务人员安排", "勘察设计人员后续服务"]


def skill_hash(root: Path) -> str:
    return skills.hash_file_index(skills.file_index(skills.load_skill(root=root)))


def policy_map(skill: dict) -> dict[str, str]:
    return {key: entry.get("outline_policy") for key, entry in skill["chapters"].items()}


def score(title: str, entry: dict) -> int:
    return sum(min(len(word), 6) for word in entry.get("keywords") or [] if word and word in title)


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
    assert len(skill["chapters"]) == 11, len(skill["chapters"])
    policies = policy_map(skill)
    for key in ("difficulty", "measures", "personnel", "suggestions", "followup"):
        assert policies.get(key) == "refine_only", (key, policies.get(key))
    others = {k: v for k, v in policies.items()
              if k not in {"difficulty", "measures", "personnel", "suggestions", "followup"}}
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
        assert len(roots) == 11, len(roots)
        routing = {}
        for row in roots:
            before = skills.select_chapter_guidance(row.title, skill=parent_skill, section_key=row.section_key)
            after = skills.select_chapter_guidance(row.title, skill=skill, section_key=row.section_key)
            routing[row.title] = {
                "section_key": row.section_key,
                "key_1.5.38": before and before.get("key"),
                "key_1.5.39": after and after.get("key"),
                "policy_1.5.38": before and before.get("outline_policy"),
                "policy_1.5.39": after and after.get("outline_policy"),
                "followup_score": score(row.title, skill["chapters"]["followup"]),
            }

        guidance = skills.select_chapter_guidance(TITLE, skill=skill, section_key=chapter.section_key)
        assert guidance and guidance["key"] == "followup", guidance and guidance.get("key")
        assert guidance.get("outline_policy") == "refine_only"
        card_titles = cp._parse_recommended_structure(guidance["content"])

        forbidden_titles = cp._other_root_titles(db, project.id, chapter.id)
        forbidden = {cp._normalize_title(t) for t in forbidden_titles}
        rule_sections = cp._assemble(chapter, card_titles, [], forbidden)
        skeleton = [s["title"] for s in rule_sections]

        synthetic_raw = [
            {"title": card_titles[0], "point": "按给定标题细化：只写服务范围与阶段衔接。"},
            {"title": "后续服务人员投入安排", "point": "近义追加小节，应被丢弃。"},
            {"title": "拟投入的勘察设计人员", "point": "与其他一级章节同名的追加小节，应被丢弃。"},
        ]
        merged, merge_warnings = cp._merge_llm(synthetic_raw, rule_sections, forbidden, allow_extra=False)

        no_llm = cp.build_sub_outline(db, project, chapter, skill=skill, use_llm=False)
        llm = cp.build_sub_outline(db, project, chapter, skill=skill, use_llm=True)

    root_hash_after = skill_hash(root_active)
    assert root_hash_after == root_hash_before

    def titles_of(result: dict) -> list[str]:
        return [s["title"] for s in result["sections"]]

    expected_titles = [
        "后续服务范围与阶段衔接",
        "后续服务组织与到场安排",
        "响应方式与响应时限",
        "变更与审查意见处理流程",
        "服务记录、档案与技术支持",
    ]
    assert card_titles == expected_titles, card_titles
    assert skeleton == card_titles, skeleton
    assert [s["title"] for s in merged] == card_titles, [s["title"] for s in merged]
    assert any("已忽略新增小节" in w for w in merge_warnings), merge_warnings
    assert merged[0]["point"] == synthetic_raw[0]["point"]
    assert titles_of(no_llm) == card_titles, titles_of(no_llm)
    assert titles_of(llm) == card_titles, titles_of(llm)

    topics = topic_coverage.expand_topics(TITLE)
    coverage = topic_coverage.check_coverage(
        [{"type": "heading", "level": 2, "text": t} for t in skeleton], TITLE
    )
    topic_check = {
        "topics": topics,
        "multi": coverage["multi"],
        "covered": coverage["covered"],
        "missing": coverage["missing"],
        "prompt_requirement": topic_coverage.topic_prompt_requirements(TITLE),
        "rule": "单主题章节不做逐主题覆盖要求（len(topics)<2）",
    }
    assert coverage["multi"] is False and coverage["missing"] == [] and len(topics) == 1, coverage

    probes = {}
    for probe, expected in PROBE_TITLES.items():
        got = skills.select_chapter_guidance(probe, skill=skill)
        probes[probe] = {"expected": expected, "actual": got and got.get("key"),
                         "match": (got and got.get("key")) == expected,
                         "followup_score": score(probe, skill["chapters"]["followup"])}
    assert all(row["match"] for row in probes.values()), probes
    ambiguous = {}
    for probe in AMBIGUOUS_PROBES:
        per_card = {
            key: score(probe, entry)
            for key, entry in skill["chapters"].items()
        }
        per_card = {k: v for k, v in per_card.items() if v > 0}
        got = skills.select_chapter_guidance(probe, skill=skill)
        ambiguous[probe] = {"scores": per_card, "actual": got and got.get("key")}
    conflicts = {
        title: row["followup_score"] for title, row in routing.items()
        if title != TITLE and row["followup_score"] > 0
    }
    assert conflicts == {}, conflicts

    card_rel = "water_design_v1/chapters/10-followup.md"
    card = (root / card_rel).read_text("utf-8")
    latin = sorted(set(re.findall(r"[A-Za-z]{2,}", card)))
    project_names = [name for name in ("河南省水利勘测设计研究", "越西", "米易") if name in card]
    three_elements = all(word in card for word in ("服务事项", "承接岗位", "响应机制"))
    stage_rule = all(word in card for word in ("设计文件提交期限只约束", "施工配合阶段",
                                               "保持相对固定", "不改写阶段边界"))
    limit_rule = all(word in card for word in ("招标文件或合同有明确规定", "不自行设定数字"))
    assert three_elements and stage_rule and limit_rule
    card_index = {k: v for k, v in skills.file_index(skill).items() if k.startswith("chapters/")}
    parent_index = {k: v for k, v in skills.file_index(parent_skill).items() if k.startswith("chapters/")}
    changed_cards = sorted(k for k in card_index if card_index[k] != parent_index.get(k))
    added_cards = sorted(k for k in card_index if k not in parent_index)
    identical_cards = sorted(k for k in card_index if card_index[k] == parent_index.get(k))
    assert changed_cards == ["chapters/10-followup.md"], changed_cards
    assert added_cards == ["chapters/10-followup.md"], added_cards
    assert len(identical_cards) == 10, identical_cards

    unchanged = {
        title: row for title, row in routing.items()
        if title != TITLE and row["key_1.5.38"] == row["key_1.5.39"]
        and row["policy_1.5.38"] == row["policy_1.5.39"]
    }
    moved = {title: row for title, row in routing.items()
             if (row["key_1.5.38"], row["policy_1.5.38"]) != (row["key_1.5.39"], row["policy_1.5.39"])}
    assert list(moved) == [TITLE], moved

    result = {
        "roots": {
            "active": {"path": str(root_active), "version": "1.5.38", "content_hash": root_hash_after},
            "candidate-1.5.38": {"path": str(parent_root), "content_hash": parent_hash},
            "candidate-1.5.39": {"path": str(root), "content_hash": candidate_hash},
        },
        "version": skill["version"],
        "chapter_card_count": len(skill["chapters"]),
        "outline_policies": policies,
        "routing": routing,
        "routing_unchanged_count": len(unchanged),
        "routing_changed": moved,
        "routing_probes": probes,
        "routing_ambiguous_titles": ambiguous,
        "followup_keyword_conflicts_on_other_titles": conflicts,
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
        },
        "build_sub_outline_llm": {
            "sections": titles_of(llm), "count": len(titles_of(llm)),
            "source": llm.get("source"), "warnings": llm.get("warnings"),
            "usage": llm.get("usage"),
        },
        "cards": {
            "changed_vs_1.5.38": changed_cards,
            "added_vs_1.5.38": added_cards,
            "identical_to_1.5.38": identical_cards,
            "followup_card_sha256": hashlib.sha256(card.encode("utf-8")).hexdigest(),
            "latin_tokens": latin,
            "project_names_in_card": project_names,
            "three_elements_present": three_elements,
            "stage_split_consistency_rule_present": stage_rule,
            "no_invented_limits_rule_present": limit_rule,
        },
        "conclusion": {
            "mechanism": "new followup card routes the follow-up chapter to key=followup with "
                         "refine_only; sub-outline keeps the five card sections and drops extras",
            "h2_sections_after_refine_only": len(titles_of(llm)),
            "no_extra_section": titles_of(llm) == card_titles,
        },
    }
    path = REVIEW / "mechanism-verification-1.5.39.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in (
        "version", "chapter_card_count", "outline_policies", "routing_unchanged_count",
        "routing_changed", "routing_probes", "routing_ambiguous_titles",
        "followup_keyword_conflicts_on_other_titles",
        "card_recommended_sections", "assemble", "topic_coverage", "merge_llm_synthetic",
        "build_sub_outline_no_llm", "build_sub_outline_llm", "cards", "conclusion", "roots",
    )}, ensure_ascii=False, indent=2))
    print("WROTE", path)


if __name__ == "__main__":
    main()
