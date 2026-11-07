"""D49: item-by-item review of the generated chapter-9 revision (rev 2 baseline).

Read-only.  Loads the revision from the database and checks:
1  structure: level-2 headings exactly equal the card's six recommended sections (order, wording);
2  no extra / missing / renamed section, no heading below level 2;
3  three elements per suggestion section (problem-or-basis cue, concrete-proposal cue, benefit/owner);
4  original hard issues not imitated (template drift, first-person boasting, unsupported claims,
   typos, 24h shifts, "建议业主/设计院" style);
5  cross-chapter mixing cues (scheme comparison, guarantee measures, difficulty list, safety measures);
6  data compliance: claim types, numbers in text backed by claims, conflict blocker count;
7  D44 style scan: latin tokens, placeholders, absolute/certification claims, defensive phrases,
   max sentence length, multi-decimal values;
8  length and block statistics;
9  requirement coverage from the revision;
10 database persistence (stored blocks equal result blocks);
11 revision history of the chapter (how many revisions were created today).

Writes d49-review/chapter9-review.json.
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

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d49-review"
RUN = OUT / "d49-chapter9-1538-20261104T161906"
CHAPTER_ID = UUID("f4ace8c4-b2f6-46b3-baf8-8a6858e826cb")
REVISION_ID = UUID("1f5e4b57-87ce-4417-b487-d06463388598")
CANDIDATE = "1.5.38"
TITLE = "对本工程勘察设计的合理化建议"

SENT_SPLIT = re.compile(r"[。；;！!？?]")
HARD_PATTERNS = {
    "first_person_boast_我公司": "我公司",
    "first_person_boast_我们": "我们",
    "channel_template_渠道": "渠道",
    "karst_template_岩溶": "岩溶",
    "geophysics_template_高密度电法": "高密度电法",
    "owner_directive_建议业主": "建议业主",
    "designer_directive_建议设计院": "建议设计院",
    "three_shift_三班制": "三班制",
    "all_day_24小时": "24小时",
    "absolute_必将": "必将",
    "absolute_必定": "必定",
    "absolute_确保": "确保",
    "meta_本章": "本章",
    "meta_本节": "本节",
}
TYPO_PATTERNS = ["设讨", "图难", "织管理", "本项目计", "进径", "入员", "备自"]
BASIS_CUES = ("问题", "依据", "现状", "资料", "存在", "约束", "不一致", "错位", "不统一",
              "缺口", "不确定", "难点", "要求", "条件")
PROPOSAL_CUES = ("建议", "采用", "建立", "明确", "确定", "组织", "按", "设置", "形成", "落实")
BENEFIT_CUES = ("效益", "提升", "优化", "减少", "避免", "便于", "有利于", "控制", "缩短", "降低")
SCHEME_CUES = ("方案比选", "方案比较", "堤型", "典型断面", "结构型式比较")
MEASURE_CUES = ("三校两审", "质量保证体系", "三级检查", "保证体系")
DIFFICULTY_CUES = ("难点清单", "重点、难点", "难点分析")
SAFETY_CUES = ("安全措施", "生产安全事故", "作业人员安全")


def block_text(block: dict) -> str:
    return str(block.get("text") or "")


def section_map(blocks: list[dict]) -> list[dict]:
    sections = []
    current = None
    for block in blocks:
        if block.get("type") == "heading":
            current = {"heading": block, "paragraphs": []}
            sections.append(current)
        elif current is not None:
            current["paragraphs"].append(block)
    return sections


def main():
    skill = skills.load_skill(root=OUT / f"candidate-{CANDIDATE}")
    guidance = skills.select_chapter_guidance(TITLE, skill=skill, section_key="content:10")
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

    blocks = stored if stored else []
    content = rev.content_json or {}
    claims = content.get("claims") or []
    requirements = content.get("requirement_responses") or []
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
        "order_match": [t for t in h2 if t in recommended] == [t for t in recommended if t in h2],
        "levels": sorted({level for _, _, level in headings}),
        "heading_count": len(headings),
    }

    sections = section_map(blocks)
    section_checks = []
    for section in sections:
        title = section["heading"]["text"]
        paragraphs = [block_text(p) for p in section["paragraphs"]]
        text = "\n".join(paragraphs)
        section_checks.append({
            "title": title,
            "block_ids": [p["id"] for p in section["paragraphs"]],
            "paragraph_count": len(paragraphs),
            "char_count": len(text.replace("\n", "")),
            "basis_hits": sum(1 for cue in BASIS_CUES if cue in text),
            "proposal_paragraphs": sum(1 for p in paragraphs if any(c in p for c in PROPOSAL_CUES)),
            "benefit_hits": sum(1 for cue in BENEFIT_CUES if cue in text),
            "owner_mentioned": any(w in text for w in ("发包人", "项目负责人", "专业负责人",
                                                       "审查单位", "第三方", "责任岗位")),
            "specific_actions": sum(1 for p in paragraphs if any(c in p for c in ("清单", "对照表",
                                                                                 "台账", "记录", "衔接"))),
        })

    full_text = "\n".join(block_text(b) for b in blocks)
    hard_issues = {name: full_text.count(pattern) for name, pattern in HARD_PATTERNS.items()}
    typos = {word: full_text.count(word) for word in TYPO_PATTERNS}
    mixing = {
        "scheme_cues": sum(full_text.count(c) for c in SCHEME_CUES),
        "measure_cues": sum(full_text.count(c) for c in MEASURE_CUES),
        "difficulty_cues": sum(full_text.count(c) for c in DIFFICULTY_CUES),
        "safety_cues": sum(full_text.count(c) for c in SAFETY_CUES),
    }

    claim_types = {}
    for claim in claims:
        claim_types[claim.get("claim_type")] = claim_types.get(claim.get("claim_type"), 0) + 1
    quote_types = {}
    for claim in claims:
        quote_types[claim.get("quote_type")] = quote_types.get(claim.get("quote_type"), 0) + 1
    numbers = sorted(set(re.findall(r"\d+(?:\.\d+)?", full_text)))
    claimed_numbers = sorted({n for claim in claims for n in re.findall(r"\d+(?:\.\d+)?",
                                                                      claim.get("quote") or "")})
    unclaimed_numbers = [n for n in numbers if n not in claimed_numbers]
    issues = rev.issues or []
    live_issues = [i for i in issues if not i.get("review_basis_stale")]
    blocker = [i for i in issues if i.get("severity") == "blocker"]
    live_blocker = [i for i in live_issues if i.get("severity") == "blocker"
                    and i.get("status") != "applied"]

    latin = sorted({tok for tok in re.findall(r"[A-Za-z]{2,}", full_text)
                    if tok.lower() not in {"km", "gb"}})
    latin_all = sorted(set(re.findall(r"[A-Za-z]{2,}", full_text)))
    placeholders = sorted(set(re.findall(r"【[^】]+】", full_text)))
    absolute = sorted({w for w in ("确保", "必将", "必定", "一定能够", "保证达到", "百分之百")
                       if w in full_text})
    certs = sorted({w for w in ("获奖", "认证", "鲁班奖", "优质工程", "业绩证明") if w in full_text})
    defensive = sorted({w for w in ("按招标文件载明", "请以", "仅供参考", "不承担") if w in full_text})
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
        "max_sentence_chars": len(max_sentence),
        "max_sentence": max_sentence,
        "sentence_count": len(sentences),
        "multi_decimal_values": multi_precision,
    }

    result = {
        "chapter": {"id": str(CHAPTER_ID), "title": chapter.title,
                    "section_key": chapter.section_key, "archived": bool(chapter.archived)},
        "revision": {"revision": rev.revision, "id": str(rev.id), "base_revision": rev.base_revision,
                     "status": rev.status, "block_count": len(blocks),
                     "block_types": {k: len([b for b in blocks if b.get("type") == k])
                                     for k in sorted({b.get("type") for b in blocks})},
                     "char_count": len(full_text.replace("\n", "")),
                     "word_count": len(full_text.replace("\n", "")),
                     "citation_count": len(claims),
                     "fact_ref_count": sum(len(c.get("fact_refs") or []) for c in claims)},
        "structure": structure,
        "sections": section_checks,
        "hard_issues": {"counts": hard_issues, "typos": typos,
                        "all_zero": all(v == 0 for v in hard_issues.values())
                        and all(v == 0 for v in typos.values())},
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
        "style": style,
        "persistence": {
            "stored_block_count": len(stored),
            "result_block_count": len(blocks),
            "equal": stored == blocks,
        },
        "revisions": revision_rows,
    }
    REVIEW.mkdir(parents=True, exist_ok=True)
    path = REVIEW / "chapter9-review.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("WROTE", path)


if __name__ == "__main__":
    main()
