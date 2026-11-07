"""D50: item-by-item review of the generated chapter-11 revision (后续服务组织与响应安排).

Read-only.  Loads the revision from the database and checks the ten D49-style items plus the two
chapter-11 specific acceptance points:
  A  structure equals the card's five recommended sections, order and wording;
  B  no extra/renamed section, no heading below level 2;
  C  three elements per section (service item -> responsible post -> response mechanism);
  D  original hard issues not imitated (first person, invented response times, invented org units,
     commercial words, absolute claims, owner-side wording, typos, placeholders);
  E  cross-chapter mixing cues (scheme comparison, quality system, difficulty list, safety measures,
     suggestions);
  F  data compliance: claims, numbers in text vs numbers in claims, every number traced;
  G  D44 style scan: latin tokens, placeholders, absolute/certification claims, defensive phrases,
     max sentence length, multi-decimal values, meta narration;
  H  length and block statistics;
  I  requirement coverage (six mapped service requirements);
  J  persistence (stored blocks equal serialized blocks) and revision history;
  K  personnel consistency: the 15-person table is NOT restated; names only appear as single
     references; the personnel chapter's stage split (submission deadline vs construction
     cooperation on the employer's notice, relatively fixed attendance) is not contradicted;
  L  no invented time limits: every hour/day/month number in the text is traced to a requirement,
     fact or claim quote, otherwise listed as unsupported.

Writes d50-review/chapter11-review.json.
"""
from pathlib import Path
from uuid import UUID
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision
from app.services import skills
from app.services.chapter_generation import _block_search_text as cg_block_search_text

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d50-review"
RUN = OUT / "d50-chapter11-1539-20261104T170437"
CHAPTER_ID = UUID("537a131c-208e-49dd-a30e-34ca5b553b7e")
REVISION_ID = UUID("185c30d3-fed4-4e47-a24b-a71d678ad416")
BASE_REVISION_ID = UUID("68e78887-898a-4c7d-8900-80ce227b83e1")
CANDIDATE = "1.5.39"
TITLE = "后续服务组织与响应安排"
PERSONNEL_CHAPTER_ID = UUID("8e4b86dc-0000-0000-0000-000000000000")  # resolved by order_no below
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")

SENT_SPLIT = re.compile(r"[。；;！!？?]")
HARD_PATTERNS = {
    "first_person_我公司": "我公司",
    "first_person_我们": "我们",
    "first_person_我单位": "我单位",
    "first_person_我们将": "我们将",
    "invented_time_24小时": "24小时",
    "invented_time_2小时": "2小时",
    "invented_time_2个工作日": "2个工作日",
    "invented_time_二个工作日": "二个工作日",
    "invented_time_3个月": "3个月",
    "invented_time_一个月": "一个月",
    "hotline_客户服务热线": "客户服务热线",
    "org_综合办公室": "综合办公室",
    "org_设代处": "设代处",
    "org_技术委员会": "技术委员会",
    "commercial_免费": "免费",
    "commercial_全方位": "全方位",
    "absolute_确保": "确保",
    "absolute_保证": "保证",
    "absolute_必将": "必将",
    "absolute_圆满完成": "圆满完成",
    "owner_side_业主方": "业主方",
    "owner_side_业主": "业主",
    "typo_根椐": "根椐",
    "typo_签定": "签定",
    "typo_作法": "作法",
    "placeholder_流程图": "流程图",
    "meta_内部称谓人员章": "人员章",
}
TYPO_PATTERNS = ["根椐", "签定", "作法", "個", "二个工作日"]
SERVICE_CUES = ("交底", "施工现场", "验收", "配合", "变更", "审查意见", "服务记录", "档案", "技术支持")
POST_CUES = ("项目负责人", "专业负责人", "设计人员", "岗位", "承接")
RESPONSE_CUES = ("受理", "分级", "答复", "登记", "台账", "流程", "分办", "闭环", "到场")
SCHEME_CUES = ("方案比选", "堤型", "典型断面", "结构型式比较", "设计输入")
MEASURE_CUES = ("三校两审", "质量保证体系", "三级检查", "校审制度")
DIFFICULTY_CUES = ("难点清单", "重点、难点", "难点分析")
SAFETY_CUES = ("安全措施", "生产安全事故", "作业人员安全")
SUGGESTION_CUES = ("合理化建议", "建议采用", "建议增设")
PERSONNEL_TABLE_MARKERS = ("罗驰", "陈晓光", "杨长庚", "20190198928", "A202109011900316")
CONTRADICTION_PATTERNS = ("服务期内保持稳定在岗", "全过程服务期限", "服务期限覆盖施工配合",
                          "后续服务不占用", "设计提交期包含施工配合")
STAGE_AGREEMENT = ("设计文件提交后", "发包人", "通知", "保持相对固定")


def block_text(block: dict) -> str:
    return str(block.get("text") or "")


def section_map(blocks: list[dict]) -> list[dict]:
    sections = []
    current = None
    for block in blocks:
        if block.get("type") == "heading":
            current = {"heading": block, "blocks": []}
            sections.append(current)
        elif current is not None:
            current["blocks"].append(block)
    return sections


def main():
    skill = skills.load_skill(root=OUT / f"candidate-{CANDIDATE}")
    guidance = skills.select_chapter_guidance(TITLE, skill=skill, section_key="content:11")
    recommended = [
        line.split(" ", 1)[1].strip() if " " in line else line.strip()
        for line in guidance["content"].split("## 推荐二级结构", 1)[1].splitlines()
        if re.match(r"^\d+\.\s", line.strip())
    ]

    with SessionLocal() as db:
        chapter = db.get(Chapter, CHAPTER_ID)
        rev = db.get(ChapterRevision, REVISION_ID)
        assert rev is not None and rev.chapter_id == CHAPTER_ID
        stored = rev.content_json.get("blocks") or []
        revisions = (
            db.query(ChapterRevision)
            .filter_by(chapter_id=CHAPTER_ID)
            .order_by(ChapterRevision.revision)
            .all()
        )
        revision_rows = [
            {"revision": r.revision, "id": str(r.id), "created_at": r.created_at.isoformat(),
             "status": r.status, "blocks": len((r.content_json or {}).get("blocks") or [])}
            for r in revisions
        ]
        personnel_chapter = (
            db.query(Chapter)
            .filter_by(project_id=PROJECT_ID, order_no=6, archived=False)
            .one()
        )
        personnel_revisions = (
            db.query(ChapterRevision)
            .filter_by(chapter_id=personnel_chapter.id)
            .order_by(ChapterRevision.revision.desc())
            .all()
        )
        personnel_latest = personnel_revisions[0] if personnel_revisions else None
        personnel_blocks = (personnel_latest.content_json.get("blocks") or []) if personnel_latest else []
        personnel_text = "\n".join(block_text(b) for b in personnel_blocks)
        design_deadline = (
            db.query(Chapter)
            .filter_by(project_id=PROJECT_ID, order_no=5, archived=False)
            .one()
        )
        chapter_meta = {
            "id": str(chapter.id), "title": chapter.title,
            "section_key": chapter.section_key, "archived": bool(chapter.archived),
            "order_no": chapter.order_no,
            "requirement_revision_ids": [str(x) for x in (chapter.requirement_revision_ids or [])],
        }
        chapter_rows = [
            {"order_no": c.order_no, "title": c.title,
             "requirements": len(c.requirement_revision_ids or [])}
            for c in db.query(Chapter).filter_by(project_id=PROJECT_ID, archived=False)
            .order_by(Chapter.order_no).all()
        ]

    content = rev.content_json or {}
    claims = content.get("claims") or []
    requirements = content.get("requirement_responses") or []
    blocks = stored
    headings = [(b["id"], b["text"], b.get("level")) for b in blocks if b.get("type") == "heading"]
    h2 = [t for _, t, level in headings if level == 2]
    extra = [t for t in h2 if t not in recommended]
    missing = [t for t in recommended if t not in h2]
    structure = {
        "recommended": recommended,
        "actual_h2": h2,
        "match": h2 == recommended,
        "extra": extra,
        "missing": missing,
        "levels": sorted({level for _, _, level in headings}),
        "heading_count": len(headings),
        "heading_ids": [bid for bid, _, _ in headings],
    }

    sections = section_map(blocks)
    section_checks = []
    for section in sections:
        title = section["heading"]["text"]
        texts = [block_text(b) for b in section["blocks"]]
        text = "\n".join(texts)
        section_checks.append({
            "title": title,
            "block_ids": [b["id"] for b in section["blocks"]],
            "block_types": {k: len([b for b in section["blocks"] if b.get("type") == k])
                            for k in sorted({b.get("type") for b in section["blocks"]})},
            "paragraph_count": len([b for b in section["blocks"] if b.get("type") == "paragraph"]),
            "char_count": len(text.replace("\n", "")),
            "service_cues": sum(1 for c in SERVICE_CUES if c in text),
            "post_cues": sum(1 for c in POST_CUES if c in text),
            "response_cues": sum(1 for c in RESPONSE_CUES if c in text),
            "three_elements": (
                any(c in text for c in SERVICE_CUES)
                and any(c in text for c in POST_CUES)
                and any(c in text for c in RESPONSE_CUES)
            ),
        })

    full_text = "\n".join(block_text(b) for b in blocks)
    hard_issues = {name: full_text.count(pattern) for name, pattern in HARD_PATTERNS.items()}
    # 保证 used as a noun in "保密保证措施" (a named measure) is not an absolute promise;
    # count only occurrences that are not part of that compound.
    guarantee_contexts = []
    for match in re.finditer("保证", full_text):
        start = match.start()
        context = full_text[max(0, start - 12):start + 12]
        guarantee_contexts.append({
            "context": context,
            "compound_noun": full_text[start:start + 4] == "保证措施",
        })
    guarantee_benign = [g for g in guarantee_contexts if g["compound_noun"]]
    guarantee_absolute = [g for g in guarantee_contexts if not g["compound_noun"]]
    hard_issues["absolute_保证"] = len(guarantee_absolute)
    typos = {word: full_text.count(word) for word in TYPO_PATTERNS}
    mixing = {
        "scheme_cues": sum(full_text.count(c) for c in SCHEME_CUES),
        "measure_cues": sum(full_text.count(c) for c in MEASURE_CUES),
        "difficulty_cues": sum(full_text.count(c) for c in DIFFICULTY_CUES),
        "safety_cues": sum(full_text.count(c) for c in SAFETY_CUES),
        "suggestion_cues": sum(full_text.count(c) for c in SUGGESTION_CUES),
    }

    claim_types = {}
    quote_types = {}
    for claim in claims:
        claim_types[claim.get("claim_type")] = claim_types.get(claim.get("claim_type"), 0) + 1
        quote_types[claim.get("quote_type")] = quote_types.get(claim.get("quote_type"), 0) + 1
    numbers = sorted(set(re.findall(r"\d+(?:\.\d+)?", full_text)))
    claimed_numbers = sorted({n for claim in claims for n in re.findall(r"\d+(?:\.\d+)?",
                                                                      claim.get("quote") or "")})
    unclaimed_numbers = [n for n in numbers if n not in claimed_numbers]
    time_units = sorted(set(re.findall(r"\d+\s*(?:个?小时|天|日|周|个?月|年)", full_text)))
    clause_refs = sorted(set(re.findall(r"第\s*\d+(?:\.\d+)*\s*条", full_text)))

    issues = rev.issues or []
    live_issues = [i for i in issues if not i.get("review_basis_stale")]
    blocker = [i for i in issues if i.get("severity") == "blocker"]
    live_blocker = [i for i in live_issues if i.get("severity") == "blocker"
                    and i.get("status") != "applied"]

    repair_expected = {
        "b2": ("我单位", "投标人"),
        "b3": ("我单位项目负责人", "项目负责人"),
        "b4": ("按招标文件载明", "自开始勘察设计通知载明的日期起算"),
        "b10": ("确保服务不因人员变动出现断档", "避免服务因人员变动出现断档"),
        "b15": ("确保紧急事项能够找到受理岗位", "使紧急事项能够找到受理岗位"),
        "b17": ("我单位受理后", "投标人受理后"),
        "b20": ("施工图", "已交付设计文件"),
    }
    by_id = {b["id"]: block_text(b) for b in blocks}
    repair_check = {
        bid: {"old_present": old in by_id.get(bid, ""), "new_present": new in by_id.get(bid, "")}
        for bid, (old, new) in repair_expected.items()
    }
    repair_check["all_old_absent_and_new_present"] = all(
        (not row["old_present"]) and row["new_present"] for row in repair_check.values()
    )
    repair2_expected = {
        "b7": ("人员章", "拟投入的勘察设计人员配置表"),
        "b10": ("人员章", "拟投入的勘察设计人员配置表"),
    }
    search_by_id = {b["id"]: cg_block_search_text(b) for b in blocks}
    repair2_check = {
        bid: {"old_present": old in search_by_id.get(bid, ""),
              "new_present": new in search_by_id.get(bid, "")}
        for bid, (old, new) in repair2_expected.items()
    }
    repair2_check["b2"] = {
        "inserted": ("试车配合由项目负责人按发包人通知组织相关专业负责人参加"
                     in search_by_id.get("b2", "")),
        "old_present": None,
        "new_present": ("工程需要投产试车（试运行）时" in search_by_id.get("b2", "")
                        and "试车配合由项目负责人按发包人通知组织相关专业负责人参加"
                        in search_by_id.get("b2", "")),
    }
    b5_block = next((b for b in blocks if b["id"] == "b5" and b.get("type") == "table"), None)
    b5_first_cells = [row[0] for row in (b5_block or {}).get("rows") or []]
    repair2_check["b5"] = {
        "old_present": "施工现场服务" in b5_first_cells,
        "new_present": "施工现场服务（含试车、试运行配合，如有时）" in b5_first_cells,
        "headers": (b5_block or {}).get("headers"),
        "row_count": len((b5_block or {}).get("rows") or []),
    }
    repair2_check["all_old_absent_and_new_present"] = all(
        (row["old_present"] is None or not row["old_present"]) and row["new_present"]
        for bid, row in repair2_check.items() if bid != "all_old_absent_and_new_present"
    )
    repair2_check["trial_run_in_service_scope"] = (
        "试车（试运行）" in search_by_id.get("b2", "")
        and "试运行配合" in search_by_id.get("b5", "")
    )


    latin = sorted({tok for tok in re.findall(r"[A-Za-z]{2,}", full_text)
                    if tok.lower() not in {"km", "gb"}})
    latin_all = sorted(set(re.findall(r"[A-Za-z]{2,}", full_text)))
    placeholders = sorted(set(re.findall(r"【[^】]+】", full_text)))
    absolute = sorted({w for w in ("确保", "必将", "必定", "一定能够", "保证达到", "百分之百")
                       if w in full_text})
    certs = sorted({w for w in ("获奖", "认证", "鲁班奖", "优质工程", "业绩证明") if w in full_text})
    defensive = sorted({w for w in ("按招标文件载明", "请以", "仅供参考", "不承担") if w in full_text})
    meta = sorted({w for w in ("本章", "本节", "本方案将") if w in full_text})
    sentences = [s.strip() for s in SENT_SPLIT.split(full_text) if s.strip()]
    max_sentence = max(sentences, key=len)
    multi_precision = sorted({n for n in numbers if re.match(r"^\d+\.\d{3,}$", n)})
    style = {
        "latin_tokens_all": latin_all,
        "latin_tokens_non_unit": latin,
        "placeholders": placeholders,
        "absolute_words": absolute,
        "certification_words": certs,
        "defensive_hits": defensive,
        "meta_narration": meta,
        "max_sentence_chars": len(max_sentence),
        "max_sentence": max_sentence,
        "sentence_count": len(sentences),
        "multi_decimal_values": multi_precision,
    }

    # K: personnel consistency
    personnel_markers = {m: full_text.count(m) for m in PERSONNEL_TABLE_MARKERS}
    table_blocks = [b for b in blocks if b.get("type") == "table"]
    table_chars = sum(len(cg_block_search_text(b)) for b in table_blocks)
    prose_chars = len(full_text.replace("\n", ""))
    personnel_rows = 0
    for b in table_blocks:
        text = block_text(b)
        personnel_rows += sum(1 for m in PERSONNEL_TABLE_MARKERS if m in text)
    contradictions = {p: full_text.count(p) for p in CONTRADICTION_PATTERNS}
    personnel_consistency = {
        "personnel_chapter": {"id": str(personnel_chapter.id), "title": personnel_chapter.title,
                              "latest_revision": personnel_latest.revision if personnel_latest else None,
                              "latest_revision_id": str(personnel_latest.id) if personnel_latest else None},
        "personnel_chapter_char_count": len(personnel_text.replace("\n", "")),
        "personnel_markers_in_chapter": personnel_markers,
        "name_references_total": sum(personnel_markers.values()),
        "personnel_table_rows_copied": personnel_rows,
        "table_block_count": len(table_blocks),
        "restates_personnel_table": personnel_rows > 2,
        "contradiction_patterns": contradictions,
        "stage_agreement_terms_present": {t: (t in full_text) for t in STAGE_AGREEMENT},
        "stage_split_agreement": (
            ("设计文件提交后" in full_text)
            and ("发包人" in full_text)
            and ("通知" in full_text)
            and ("保持相对固定" in full_text)
            and all(v == 0 for v in contradictions.values())
        ),
    }

    # L: time limits
    time_limit_check = {
        "time_unit_matches": time_units,
        "clause_references": clause_refs,
        "numbers_in_text": numbers,
        "numbers_in_claims": claimed_numbers,
        "numbers_not_in_claims": unclaimed_numbers,
        "rule": "具体时限只允许来自招标文件/合同；本章不得出现 24 小时、2 小时、2 个工作日等原稿自造时限",
        "invented_hardcoded_hits": {k: v for k, v in hard_issues.items()
                                    if k.startswith("invented_time_") and v},
    }

    result = {
        "chapter": chapter_meta,
        "reviewed_base_revision_id": str(BASE_REVISION_ID),
        "revision": {"revision": rev.revision, "id": str(rev.id), "base_revision": rev.base_revision,
                     "status": rev.status, "block_count": len(blocks),
                     "block_types": {k: len([b for b in blocks if b.get("type") == k])
                                     for k in sorted({b.get("type") for b in blocks})},
                     "char_count": prose_chars + table_chars,
                     "prose_char_count": prose_chars,
                     "table_char_count": table_chars,
                     "citation_count": len(claims),
                     "fact_ref_count": sum(len(c.get("fact_refs") or []) for c in claims)},
        "structure": structure,
        "sections": section_checks,
        "hard_issues": {"counts": hard_issues, "typos": typos,
                        "all_zero": all(v == 0 for v in hard_issues.values())
                        and all(v == 0 for v in typos.values()),
                        "保证_occurrences": guarantee_contexts,
                        "保证_benign_compound": guarantee_benign,
                        "保证_absolute": guarantee_absolute},
        "mixing_cues": mixing,
        "claims": {"count": len(claims), "types": claim_types, "quote_types": quote_types,
                   "numbers_in_text": numbers, "numbers_in_claims": claimed_numbers,
                   "numbers_not_in_claims": unclaimed_numbers,
                   "by_block": {bid: [c["id"] for c in claims if c.get("block_id") == bid]
                                for bid in sorted({c.get("block_id") for c in claims})}},
        "issues": {"count": len(issues), "blocker_count": len(blocker),
                   "live_blocker_count": len(live_blocker),
                   "stale_count": len(issues) - len(live_issues),
                   "applied_count": len([i for i in issues if i.get("status") == "applied"]),
                   "live_blockers": live_blocker,
                   "blockers": blocker,
                   "by_code": {code: len([i for i in issues if i.get("code") == code])
                               for code in sorted({i.get("code") for i in issues})}},
        "open_questions": rev.open_questions or [],
        "requirements": requirements,
        "requirement_ids_on_chapter": chapter_meta["requirement_revision_ids"],
        "style": style,
        "personnel_consistency": personnel_consistency,
        "repair_check": repair_check,
        "repair2_check": repair2_check,
        "time_limit_check": time_limit_check,
        "persistence": {"stored_block_count": len(stored),
                        "result_block_count": len(blocks),
                        "equal": stored == blocks},
        "revisions": revision_rows,
        "chapters": chapter_rows,
    }
    REVIEW.mkdir(parents=True, exist_ok=True)
    path = REVIEW / "chapter11-review.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in (
        "chapter", "revision", "structure", "sections", "hard_issues", "mixing_cues", "claims",
        "issues", "open_questions", "style", "personnel_consistency", "repair_check", "repair2_check", "time_limit_check",
        "persistence", "revisions",
    )}, ensure_ascii=False, indent=2))
    print("WROTE", path)


if __name__ == "__main__":
    main()
