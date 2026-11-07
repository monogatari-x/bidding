"""D50 Phase B: original chapter (reference item 3514-3595) analysis and card-coverage gap.

Read-only with respect to app/, DB content and every skill root.  Writes
d50-review/phase-b-original-analysis.json.
"""
from pathlib import Path
from uuid import UUID
from collections import Counter
from difflib import SequenceMatcher
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Chapter
from app.services import chapter_plan as cp, skills, topic_coverage

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d50-review"
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")
CHAPTER_ID = UUID("537a131c-208e-49dd-a30e-34ca5b553b7e")
TITLE = "后续服务人员安排"
START, END = 3514, 3596

HARD_ISSUES = {
    "company_self_reference": ["我公司", "我们的", "我们将", "我们会"],
    "unsupported_response_time": ["24小时", "2小时", "2个工作日", "二个工作日", "3个月",
                                  "一个月内", "全天候", "客户服务热线"],
    "unsupported_org_unit": ["综合办公室", "设代处", "技术委员会", "主管技术总监",
                             "公司最优秀的专家咨询团队"],
    "unverified_commercial": ["免费", "优质", "全方位", "快捷、周到、规范", "优秀满意"],
    "absolute_claims": ["确保", "保证", "必将", "必定", "圆满完成"],
    "owner_side_wording": ["业主方", "业主意见", "为业主服务", "建设单位", "采购人"],
    "typos": ["根椐", "签定", "作法", "二个工作日", "勘察设计后续服务归口"],
    "placeholder": ["流程图"],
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
    counts["company_self_reference"]["total"] = sum(
        counts["company_self_reference"][w] for w in ("我公司", "我们的", "我们将", "我们会")
    )
    counts["unsupported_response_time"]["total"] = sum(
        counts["unsupported_response_time"][w] for w in
        ("24小时", "2小时", "2个工作日", "二个工作日", "3个月", "一个月内", "全天候", "客户服务热线")
    )

    norm = [re.sub(r"\s", "", t) for t in body]
    duplicates = []
    for i in range(len(norm)):
        for j in range(i + 1, len(norm)):
            if len(norm[i]) >= 40 and len(norm[j]) >= 40:
                ratio = SequenceMatcher(None, norm[i], norm[j]).ratio()
                if ratio >= 0.85:
                    duplicates.append({"first": i, "second": j, "ratio": round(ratio, 4),
                                       "first_text": body[i][:70], "second_text": body[j][:70]})

    numbered = [t for t in body if re.match(r"^[（(]\d+[）)]", t)]
    groups: list[list[int]] = []
    for text in numbered:
        number = int(re.match(r"^[（(](\d+)[）)]", text).group(1))
        if groups and groups[-1] and number > groups[-1][-1]:
            groups[-1].append(number)
        else:
            groups.append([number])
    missing_numbers = [
        {"group_start": min(seq), "group_end": max(seq),
         "present": seq,
         "missing": [n for n in range(min(seq), max(seq) + 1) if n not in seq]}
        for seq in groups
        if seq and max(seq) - min(seq) + 1 > len(set(seq))
    ]

    with SessionLocal() as db:
        chapter = db.get(Chapter, CHAPTER_ID)
        skill = skills.load_skill(root=Path("skills"))
        guidance = skills.select_chapter_guidance(
            chapter.title, skill=skill, section_key=chapter.section_key
        )
        forbidden_titles = cp._other_root_titles(db, project_id=PROJECT_ID, chapter_id=CHAPTER_ID)
        forbidden = {cp._normalize_title(t) for t in forbidden_titles}
        sections = cp._assemble(
            chapter, cp._parse_recommended_structure(guidance["content"]), [], forbidden
        )
        routing_all = {}
        for row in db.query(Chapter).filter_by(project_id=PROJECT_ID, archived=False).all():
            g = skills.select_chapter_guidance(row.title, skill=skill, section_key=row.section_key)
            routing_all[row.title] = g and g["key"]

    result = {
        "range": {
            "start_item": START,
            "end_item_exclusive": END,
            "item_count": len(items),
            "non_empty_count": len(body),
            "chars_excluding_space": chars,
            "heading_structure": {
                "h4": [t for it, t in zip(items, texts)
                       if str(it.get("style_name")) == "heading 4" and t],
                "h5": [t for it, t in zip(items, texts)
                       if str(it.get("style_name")) == "heading 5" and t],
            },
            "table_count": 0,
            "image_placeholders": [t for t in body if t == "流程图"],
            "reference_toc_chapter": "十一、 后续服务（TOC item 188；正文标题 3514 被设为 heading 4）",
        },
        "style_counts": dict(styles),
        "hard_issues": counts,
        "duplicated_paragraphs": duplicates,
        "numbered_item_count": len(numbered),
        "missing_item_numbers": missing_numbers,
        "topics": topic_coverage.expand_topics(TITLE),
        "routing_under_1.5.38": {
            "guidance_key": guidance["key"],
            "outline_policy": guidance.get("outline_policy"),
            "all_chapters": routing_all,
        },
        "assembled_sections_under_1.5.38": [s["title"] for s in sections],
        "coverage_gap": [
            "第 11 章在 1.5.38 下被 personnel 卡命中（标题含“人员安排”，得分 6），会按人员章骨架"
            "生成名单、资格与阶段投入，必然复述 15 人表并与第 6 章冲突。",
            "personnel 卡的“服务期限与阶段分列”只给了一句话的施工配合安排，没有后续服务范围、"
            "响应机制、变更与审查意见流程、服务记录等写法。",
            "没有“时限须有招标文件或合同依据”的约束；原稿自造 24 小时、2 小时、2 个工作日、"
            "3 个月回访、1 个月总结等时限，招标文件没有对应条款。",
            "没有“不新设未经载明的机构”的约束；原稿出现综合办公室、设代处、公司技术委员会、"
            "主管技术总监等人员章与招标文件均未载明的组织。",
            "没有与人员章的正向分工：应写“如何组织已报人员到场”，不是重抄人名表；"
            "本章与人员章、措施章、方案章、安全章、建议章的边界需写入卡片。",
        ],
        "conclusion": (
            "新增 chapters/10-followup.md 并在 manifest 末尾登记 followup 卡（refine_only），"
            "关键词覆盖“后续服务人员安排/后续服务人员/后续服务/服务人员安排”；personnel 卡不改，"
            "靠关键词得分差（22 对 6）让本章改路由，其余 10 章路由不变。"
        ),
    }
    path = REVIEW / "phase-b-original-analysis.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("WROTE", path)


if __name__ == "__main__":
    main()
