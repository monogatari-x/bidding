"""D49 Phase B: original chapter-9 analysis, hard-issue inventory and card-coverage gap.

Read-only.  Reads the reference docx item dump and the active skill (1.5.37); never writes app/,
the active root or any candidate.  Writes d49-review/phase-b-original-analysis.json.
"""
from pathlib import Path
from uuid import UUID
from collections import Counter
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Chapter, Project
from app.services import chapter_plan as cp, skills, topic_coverage

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d49-review"
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")
CHAPTER_ID = UUID("f4ace8c4-b2f6-46b3-baf8-8a6858e826cb")
TITLE = "对本工程勘察设计的合理化建议"
START, END = 3461, 3514

HARD_ISSUES = {
    "company_self_reference": ["我公司", "我们准备", "我公司的"],
    "template_from_channels": ["渠道", "岩溶", "高密度电法", "干钻", "找水"],
    "advice_to_owner": ["建议业主", "建议设计院"],
    "unreasonable_schedule": ["三班制", "24小时施工"],
    "typos": ["设讨", "图难", "织管理", "本项目计", "进径", "入员", "备自", "责自"],
    "absolute_claims": ["确保工程设计", "必将", "必定会"],
    "benefit_words": ["节约", "缩短", "提高", "减少", "避免", "效益"],
}


def main():
    data = json.loads((OUT / "reference-docx.json").read_text("utf-8"))
    items = data["items"][START:END]
    texts = [(it.get("text") or "").strip() for it in items]
    body = [t for t in texts if t]
    chars = sum(len(re.sub(r"\s", "", t)) for t in body)
    styles = Counter((it.get("style_name") or it.get("kind")) for it in items if (it.get("text") or "").strip())

    counts = {
        key: {word: sum(t.count(word) for t in body) for word in words}
        for key, words in HARD_ISSUES.items()
    }
    counts["company_self_reference"]["total_hits"] = sum(
        counts["company_self_reference"][w] for w in ("我公司", "我们准备")
    )
    counts["advice_to_owner"]["total"] = sum(
        counts["advice_to_owner"][w] for w in ("建议业主", "建议设计院")
    )

    # Duplicated / near-duplicated suggestions: pairs with similarity >= 0.85.
    from difflib import SequenceMatcher
    norm = [re.sub(r"\s", "", t) for t in body]
    duplicates = []
    for i in range(len(norm)):
        for j in range(i + 1, len(norm)):
            if len(norm[i]) >= 40 and len(norm[j]) >= 40:
                ratio = SequenceMatcher(None, norm[i], norm[j]).ratio()
                if ratio >= 0.85:
                    duplicates.append(
                        {"first": i, "second": j, "ratio": round(ratio, 4),
                         "first_text": body[i][:70], "second_text": body[j][:70]}
                    )

    # Numbered items and whether each has a benefit/effect statement.
    numbered = [t for t in body if re.match(r"^[（(]\d+[）)]", t) or re.match(r"^\d+[）)]", t)]
    with_benefit = [t for t in numbered if any(w in t for w in HARD_ISSUES["benefit_words"])]

    with SessionLocal() as db:
        project = db.get(Project, PROJECT_ID)
        chapter = db.get(Chapter, CHAPTER_ID)
        skill = skills.load_skill(root=Path("skills"))
        guidance = skills.select_chapter_guidance(
            chapter.title, skill=skill, section_key=chapter.section_key
        )
        forbidden_titles = cp._other_root_titles(db, project.id, chapter.id)
        forbidden = {cp._normalize_title(t) for t in forbidden_titles}
        sections = cp._assemble(chapter, cp._parse_recommended_structure(guidance["content"]),
                                [], forbidden)
        routing_all = {}
        for row in db.query(Chapter).filter_by(project_id=PROJECT_ID, archived=False).all():
            g = skills.select_chapter_guidance(row.title, skill=skill, section_key=row.section_key)
            routing_all[row.title] = g and g["key"]

    result = {
        "range": {
            "start_item": START,
            "end_item_exclusive": END,
            "next_heading": "后续服务人员安排",
            "item_count": len(items),
            "non_empty_count": len(body),
            "chars_excluding_space": chars,
        },
        "style_counts": dict(styles),
        "headings": [t for t in body if t in {
            "对本工程勘察设计的合理化建议",
            "基础资料收集方面合理化建议",
            "测绘工作合理化建议",
            "勘察工作合理化建议",
            "设计工作合理化建议",
            "其他合理化建议",
            "有利于缩短工期的合理化建议",
            "有利于保障工程质量的合理化建议",
        }],
        "hard_issues": counts,
        "duplicated_suggestion_paragraphs": duplicates,
        "numbered_item_count": len(numbered),
        "numbered_items_with_benefit_word": len(with_benefit),
        "topics": topic_coverage.expand_topics(TITLE),
        "routing_under_1.5.37": {
            "guidance_key": guidance["key"],
            "outline_policy": guidance.get("outline_policy"),
            "all_chapters": routing_all,
        },
        "assembled_sections_under_1.5.37": [s["title"] for s in sections],
        "coverage_gap": [
            "第 9 章无专属卡片，标题含“合理化建议”被 difficulty 卡的关键词命中，路由到“重点、难点分析”，"
            "按 difficulty 的六节骨架生成，内容必然写成难点与对策，与本章评分意图不符。",
            "difficulty 卡第 6 节已改为“资料缺口与动态复核”，不再提供建议写法，本章没有任何可用的结构或边界。",
            "缺少“问题或依据—具体建议—预期效益或归属”的三要素约束，原稿大量条目只有做法没有依据和效果。",
            "缺少正向分工表述：本章应写“在既有方案基础上还可改进什么”，不是重复方案、措施、难点或安全内容。",
            "缺少“不改变招标范围/建设标准”和“不替发包人作决定”的边界，原稿出现建议业主规范监理制度、引入验证孔等越位内容。",
        ],
        "conclusion": "需要新增 chapters/09-suggestions.md 并在 manifest 注册 suggestions 卡；difficulty 卡无需再改，"
                      "但 manifest 中 difficulty 的“合理化建议”关键词应移除，否则两卡竞争且旧卡胜出。",
    }
    path = REVIEW / "phase-b-original-analysis.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("WROTE", path)


if __name__ == "__main__":
    main()
