"""D50: freeze candidate 1.5.39 (follow-up-service chapter card) and record self-checks.

Read-only with respect to app/, the active root, earlier candidates and versions/.
Writes candidate-1.5.39.json: full file hash index, content hash, per-file diff against 1.5.38,
routing before/after for every active chapter title, policy map, assembly check, topic coverage,
keyword-conflict probes and pointers to the test_d14 and mechanism-check evidence.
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
REVIEW = OUT / "d50-review"
VERSION = "1.5.39"
PARENT = "1.5.38"
PARENT_HASH = "8ae9fc11d9a04d4b2c272e92b4f22c08c7dda04375da8c325e7e6a966d6cff53"
TITLE = "后续服务人员安排"
CARD = "water_design_v1/chapters/10-followup.md"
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
    assert active_hash == PARENT_HASH, "active root must still be 1.5.38"
    assert len(skill["chapters"]) == 11
    assert len(parent_skill["chapters"]) == 10

    changed_files = sorted(k for k in index if index[k] != parent_index.get(k))
    identical_files = sorted(k for k in index if index[k] == parent_index.get(k))
    added_files = sorted(k for k in index if k not in parent_index)
    removed_files = sorted(k for k in parent_index if k not in index)
    assert changed_files == ["chapters/10-followup.md", "manifest.yaml"], changed_files
    assert added_files == ["chapters/10-followup.md"], added_files
    assert removed_files == []

    card_files = {k: v for k, v in index.items() if k.startswith("chapters/")}
    parent_card_files = {k: v for k, v in parent_index.items() if k.startswith("chapters/")}
    changed_cards = sorted(k for k in card_files if card_files[k] != parent_card_files.get(k))
    identical_cards = sorted(k for k in card_files if card_files[k] == parent_card_files.get(k))
    assert changed_cards == ["chapters/10-followup.md"], changed_cards
    assert len(identical_cards) == 10, identical_cards

    parent_kw = {key: list(entry.get("keywords") or []) for key, entry in parent_skill["chapters"].items()}
    now_kw = {key: list(entry.get("keywords") or []) for key, entry in skill["chapters"].items()}
    keyword_diff = {
        key: {"removed": sorted(set(parent_kw.get(key, [])) - set(now_kw.get(key, []))),
              "added": sorted(set(now_kw.get(key, [])) - set(parent_kw.get(key, [])))}
        for key in sorted(set(parent_kw) | set(now_kw))
        if sorted(set(parent_kw.get(key, [])) - set(now_kw.get(key, [])))
        or sorted(set(now_kw.get(key, [])) - set(parent_kw.get(key, [])))
    }
    assert keyword_diff == {"followup": {"removed": [],
                                         "added": sorted(["后续服务人员安排", "后续服务人员",
                                                          "后续服务", "服务人员安排"])}}, keyword_diff

    policies = {key: entry.get("outline_policy") for key, entry in skill["chapters"].items()}
    assert policies["followup"] == "refine_only"
    assert list(skill["chapters"])[-1] == "followup"

    guidance = skills.select_chapter_guidance(TITLE, skill=skill, section_key="content:11")
    assert guidance and guidance["key"] == "followup", guidance and guidance.get("key")
    assert guidance.get("outline_policy") == "refine_only"
    guidance_titles = cp._parse_recommended_structure(guidance["content"])

    chapter = SimpleNamespace(title=TITLE, section_key="content:11")
    assembled = cp._assemble(chapter, guidance_titles, [], set())
    titles = [item["title"] for item in assembled]
    assert titles == guidance_titles, titles

    topics = topic_coverage.expand_topics(TITLE)
    coverage = topic_coverage.check_coverage(
        [{"type": "heading", "level": 2, "text": t} for t in titles], TITLE
    )
    assert coverage["multi"] is False and coverage["missing"] == []

    routing = {}
    with SessionLocal() as db:
        project = db.get(Project, __import__("uuid").UUID(PROJECT_ID))
        rows = (db.query(Chapter).filter_by(project_id=project.id, archived=False)
                .order_by(Chapter.order_no).all())
        assert len(rows) == 11
        for row in rows:
            before = skills.select_chapter_guidance(row.title, skill=parent_skill,
                                                    section_key=row.section_key)
            after = skills.select_chapter_guidance(row.title, skill=skill,
                                                   section_key=row.section_key)
            routing[row.title] = {
                "order_no": row.order_no,
                "section_key": row.section_key,
                "key_1.5.38": before and before.get("key"),
                "key_1.5.39": after and after.get("key"),
                "policy_1.5.38": before and before.get("outline_policy"),
                "policy_1.5.39": after and after.get("outline_policy"),
            }
    changed_routing = {t: r for t, r in routing.items()
                       if (r["key_1.5.38"], r["policy_1.5.38"]) != (r["key_1.5.39"], r["policy_1.5.39"])}
    assert list(changed_routing) == [TITLE], changed_routing
    assert changed_routing[TITLE]["key_1.5.39"] == "followup"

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
            "D50 chapter-11 (任务书称第 10 章) 后续服务人员安排 closure. (1) 新增 chapters/10-followup.md："
            "固定五个二级结构（后续服务范围与阶段衔接 / 后续服务组织与到场安排 / 响应方式与响应时限 / "
            "变更与审查意见处理流程 / 服务记录、档案与技术支持），每类服务按“服务事项—承接岗位—响应机制”"
            "三要素写；写明与人员章的一致性规则（沿用人员章的阶段分列，文件提交期限只约束到提交，施工配合"
            "按发包人通知启动并保持相对固定；不重复具名人员表、不新增名单外人员）；时限/驻场人数/回访频次"
            "只有招标文件或合同依据才写数字，无依据只写机制；对人员、组织机构、方案、措施、难点、安全、"
            "建议七类相邻章节写正向分工；禁止编造时限、机构、业绩、服务过程数据。 (2) followup 卡登记在"
            "章节表末尾、outline_policy: refine_only，子大纲只能细化不能追加近义小节（追加位置放末尾以"
            "保持 scoring:N 位置兜底索引不变）。 (3) 本章标题在 1.5.38 下被 personnel 卡命中（人员安排 4 + "
            "人员 2 = 6），会按人员章骨架生成名单并复述第 6 章；新增卡后关键词得分 22，路由改为 followup；"
            "其余十个一级章节的路由与策略与 1.5.38 完全一致（followup 关键词对其他十个标题得分均为 0）。"
            "其余十个章节卡与 1.5.38 逐字节相同。冻结候选，未 apply，活动根仍为 1.5.38。"
        ),
        "outline_policies": policies,
        "changed_files_vs_1.5.38": changed_files,
        "added_files_vs_1.5.38": added_files,
        "removed_files_vs_1.5.38": removed_files,
        "identical_file_count": len(identical_files),
        "changed_chapter_cards_vs_1.5.38": changed_cards,
        "identical_chapter_cards_vs_1.5.38": identical_cards,
        "keyword_diff_vs_1.5.38": keyword_diff,
        "routing": {
            "title": TITLE,
            "section_key": "content:11",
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
            "followup_card_sha256": hashlib.sha256(card.encode("utf-8")).hexdigest(),
            "followup_card_latin_tokens": latin,
            "project_names": project_names,
            "three_elements_present": all(w in card for w in ("服务事项", "承接岗位", "响应机制")),
            "stage_split_consistency_rule_present": all(
                w in card for w in ("设计文件提交期限只约束", "施工配合阶段", "保持相对固定", "不改写阶段边界")
            ),
            "no_invented_limits_rule_present": all(
                w in card for w in ("招标文件或合同有明确规定", "不自行设定数字")
            ),
            "division_of_work_sections": [
                line[2:].strip() for line in card.splitlines()
                if line.startswith("- ") and "章" in line
            ],
        },
        "evidence": {
            "phase_a": "d50-review/phase-a-entities.json",
            "phase_b": "d50-review/phase-b-original-analysis.json",
            "test_d14_baseline_1.5.38": "d50-review/test-d14-baseline-1.5.38.log",
            "test_d14_candidate_1.5.39": "d50-review/test-d14-candidate-1.5.39.log",
            "test_d14_negative_control_vs_root": "d50-review/test-d14-updated-assertions-vs-root-1.5.38.log",
            "mechanism_check": "d50-review/mechanism-verification-1.5.39.json",
            "test_d14_update": (
                "backend/tests/test_d14_skills.py: chapter count 10→11 (skill_load, skills API list and "
                "detail) and expected mapping adds \"后续服务人员安排\": \"followup\""
            ),
        },
    }
    (OUT / f"candidate-{VERSION}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({k: result[k] for k in (
        "version", "content_hash", "file_count", "parent_hash", "active_root_hash",
        "active_root_unchanged", "outline_policies", "changed_files_vs_1.5.38",
        "added_files_vs_1.5.38", "changed_chapter_cards_vs_1.5.38",
        "identical_chapter_cards_vs_1.5.38", "keyword_diff_vs_1.5.38", "routing",
        "routing_changed_chapters", "routing_unchanged_count", "topic_coverage",
        "guidance_sections", "assembled_sections", "assembled_count", "fallback_appended",
        "renamed_by_other_chapter_guard", "card_checks",
    )}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
