"""D48: verification bundle for the generated chapter-8 revision.

Read-only.  Takes the run directory (result.json + summary.json) and writes a review bundle into
d48-review/.  Checks, in one pass:
  * structure: exactly the six candidate-card sections, in card order, no extra/fallback/renamed
  * topic coverage for the chapter title (勘察设计工作重点 / 难点分析)
  * 重点/难点/对策 presence and "countermeasure points at another chapter" keywords
  * original hard-issue patterns absent (company self-reference, land-consolidation template,
    unsupported geology, out-of-scope waterside design, 12-point EIA list, 24h shifts,
    owner-side advice, absolute assurances, template typos)
  * D44-style scans: Latin tokens, placeholders, meta narrative, defensive hits, absolutes,
    multi-precision numbers, sentence length
  * data compliance: claims (unique ids/blocks, quote types), blockers, citations, fact refs
  * mapped requirement coverage
  * DB round-trip
Re-runnable for a repaired revision.
"""
from pathlib import Path
from uuid import UUID
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision, RequirementRevision
from app.services import chapter_generation as cg, chapter_plan as cp, skills, topic_coverage

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d48-review"
CHAPTER_ID = UUID("fc8c961e-9f4a-44c1-b82e-6745efe34431")
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")
CANDIDATE = "1.5.37"
TITLE = "勘察设计工作重点、难点分析"

LATIN_RE = re.compile(r"[A-Za-z]{2,}")
NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
SENTENCE_SPLIT_RE = re.compile(r"[。！？；]")
META_RE = re.compile(r"本章|本节将|本节主要|下面介绍|如上所述")
PLACEHOLDER_RE = re.compile(r"【待核实】|【待确认】|待补充|XX|xx")
ABSOLUTE_RE = re.compile(r"100%|百分之百|零泄密|一次审查通过|一次性通过|送省报优|认证证书")
DEFENSIVE_RE = re.compile(r"按招标文件载明|以.{0,8}为准|不予承诺|不承担")

HARD_ISSUES = {
    "company_self_reference": re.compile(r"我公司|我单位|本公司"),
    "land_consolidation_template": re.compile(r"土地平整|灌溉保证率|农田防护|标志桩|天然气管道|通讯管道"),
    "unsupported_geology": re.compile(r"漂卵石|卵石层|青苗"),
    "out_of_scope_waterside_design": re.compile(r"亲水|观景平台|亲水平台|人文景观"),
    "generic_eia_list": re.compile(r"环境影响评价"),
    "round_the_clock_construction": re.compile(r"三班制|24小时施工|24 小时施工"),
    "owner_side_advice": re.compile(r"监理制度|验证孔|建议发包人增设"),
    "absolute_assurance": re.compile(r"确保.{0,12}(抵御|不受|不发生)|人水和谐|彻底消除"),
    "template_typos": re.compile(r"设讨|图难|备自|织管理|本项目计"),
}
POINTING_RE = re.compile(r"指向|归(?:方案|措施|安全|合理化建议)章|由.{0,12}章(?:承接|落实|展开)")
COUNTERMEASURE_RE = re.compile(r"对策为|对策是|对策包括|应对对策|措施为")
KEYPOINT_RE = re.compile(r"重点")
DIFFICULTY_RE = re.compile(r"难点")


def block_text(block: dict) -> str:
    if block.get("type") == "table":
        return " ".join(" ".join(str(c) for c in row) for row in block.get("rows") or [])
    return str(block.get("text") or "")


def sections(blocks: list[dict]) -> list[dict]:
    result = []
    current = {"heading": None, "blocks": []}
    for block in blocks:
        if block.get("type") == "heading":
            if current["heading"] is not None:
                result.append(current)
            current = {"heading": block, "blocks": []}
        else:
            current["blocks"].append(block)
    if current["heading"] is not None:
        result.append(current)
    return result


def scan(blocks: list[dict]) -> dict:
    paragraphs = [b for b in blocks if b.get("type") == "paragraph"]
    texts = [block_text(b) for b in paragraphs]
    joined = "\n".join(texts)
    sentences = [s for s in SENTENCE_SPLIT_RE.split(joined) if s.strip()]
    return {
        "latin_tokens": sorted(set(LATIN_RE.findall(joined))),
        "numbers": [
            {"block": b["id"], "numbers": sorted(set(NUMBER_RE.findall(block_text(b))))}
            for b in blocks
            if NUMBER_RE.findall(block_text(b))
        ],
        "meta_narrative": [s for s in sentences if META_RE.search(s)],
        "placeholders": PLACEHOLDER_RE.findall(joined),
        "absolute_or_cert": ABSOLUTE_RE.findall(joined),
        "defensive_hits": [
            {"block": b["id"], "hit": DEFENSIVE_RE.findall(block_text(b))}
            for b in blocks
            if DEFENSIVE_RE.search(block_text(b))
        ],
        "multi_precision": sorted(set(re.findall(r"\d+\.\d{3,}", joined))),
        "max_sentence_chars": max((len(s) for s in sentences), default=0),
        "pointing_sentences": [s for s in sentences if POINTING_RE.search(s)],
        "countermeasure_sentences": [s for s in sentences if COUNTERMEASURE_RE.search(s)],
    }


def hard_issue_scan(blocks: list[dict]) -> dict:
    texts = [block_text(b) for b in blocks]
    joined = "\n".join(texts)
    return {
        key: {
            "count": len(pattern.findall(joined)),
            "hits": sorted(set(pattern.findall(joined))),
        }
        for key, pattern in HARD_ISSUES.items()
    }


def main(run_dir: str):
    run = Path(run_dir)
    result = json.loads((run / "result.json").read_text("utf-8"))
    rev = result["revision"]
    blocks = rev["blocks"]
    headings = [b for b in blocks if b.get("type") == "heading"]
    heading_texts = [b.get("text") for b in headings]
    secs = sections(blocks)

    skill = skills.load_skill(root=OUT / f"candidate-{CANDIDATE}")
    card = skills.select_chapter_guidance(TITLE, skill=skill, section_key="content:9")
    card_titles = cp._parse_recommended_structure(card["content"])
    structure_ok = heading_texts == card_titles

    per_section = []
    for s in secs:
        text = "\n".join(block_text(b) for b in s["blocks"])
        per_section.append(
            {
                "heading": s["heading"]["text"],
                "heading_block": s["heading"]["id"],
                "level": s["heading"].get("level"),
                "paragraphs": sum(1 for b in s["blocks"] if b.get("type") == "paragraph"),
                "tables": sum(1 for b in s["blocks"] if b.get("type") == "table"),
                "chars": len(text),
                "keypoint_hits": len(KEYPOINT_RE.findall(text)),
                "difficulty_hits": len(DIFFICULTY_RE.findall(text)),
                "pointing_hits": len(POINTING_RE.findall(text)),
                "countermeasure_hits": len(COUNTERMEASURE_RE.findall(text)),
            }
        )

    claims = rev.get("claims") or []
    claim_ids = [c.get("id") for c in claims]
    claim_blocks = [c.get("block_id") for c in claims]
    issue_codes: dict[str, int] = {}
    for issue in result.get("issues") or []:
        issue_codes[issue.get("code")] = issue_codes.get(issue.get("code"), 0) + 1

    with SessionLocal() as db:
        chapter = db.get(Chapter, CHAPTER_ID)
        requirements = (
            db.query(RequirementRevision)
            .filter(RequirementRevision.id.in_(
                [UUID(str(x)) for x in chapter.requirement_revision_ids or []]))
            .all()
        )
        req_rows = []
        for r in requirements:
            quote = r.quote or ""
            req_rows.append(
                {
                    "id": str(r.id),
                    "logical_id": str(getattr(r, "logical_id", "") or ""),
                    "category": r.category,
                    "mandatory": getattr(r, "mandatory", None),
                    "disqualifying": getattr(r, "disqualifying", None),
                    "score": getattr(r, "score", None),
                    "quote_excerpt": quote[:120],
                    "chapter_heading_hits": [
                        h for h in heading_texts
                        if any(token and token in h for token in re.split(r"[、，,/]", quote[:40]))
                    ],
                }
            )
        stored = db.get(ChapterRevision, UUID(str(rev["id"])))
        stored_blocks = (stored.content_json or {}).get("blocks") if stored else None
        stored_ids = [b["id"] for b in stored_blocks or []]

    original_chars = 8917
    char_count = sum(len(cg._block_search_text(b)) for b in blocks)
    scans = scan(blocks)
    hard = hard_issue_scan(blocks)

    evidence = {
        "run": str(run),
        "skill_version": CANDIDATE,
        "skill_hash": json.loads((OUT / f"candidate-{CANDIDATE}.json").read_text("utf-8"))["content_hash"],
        "revision": {
            "revision": rev.get("revision"),
            "revision_id": rev.get("id"),
            "base_revision": rev.get("base_revision"),
            "blocks": len(blocks),
            "headings": len(headings),
            "paragraphs": sum(1 for b in blocks if b.get("type") == "paragraph"),
            "tables": sum(1 for b in blocks if b.get("type") == "table"),
            "word_count": rev.get("word_count"),
            "char_count": char_count,
            "claim_count": len(claims),
            "citation_count": rev.get("citation_count"),
            "fact_ref_count": rev.get("fact_ref_count"),
            "sub_outline_source": (rev.get("sub_outline") or {}).get("source"),
            "sub_outline_titles": [s.get("title") for s in (rev.get("sub_outline") or {}).get("sections") or []],
            "sub_outline_warnings": (rev.get("sub_outline") or {}).get("warnings"),
        },
        "structure": {
            "card_titles": card_titles,
            "heading_texts": heading_texts,
            "match": structure_ok,
            "heading_count": len(heading_texts),
            "extra": [h for h in heading_texts if h not in card_titles],
            "missing": [t for t in card_titles if t not in heading_texts],
            "renamed_by_other_chapter_guard": [
                h for h in heading_texts
                if cp._normalize_title(h) not in {cp._normalize_title(c) for c in card_titles}
            ],
            "levels": sorted({h.get("level") for h in headings}),
        },
        "sections": per_section,
        "topic_coverage": topic_coverage.check_coverage(blocks, TITLE),
        "hard_issues": hard,
        "hard_issue_conclusion": {
            key: ("absent" if value["count"] == 0 else "present")
            for key, value in hard.items()
        },
        "countermeasure_pointing": {
            "pointing_sentences": scans["pointing_sentences"],
            "countermeasure_sentences": scans["countermeasure_sentences"],
            "pointing_count": len(scans["pointing_sentences"]),
            "countermeasure_count": len(scans["countermeasure_sentences"]),
        },
        "scans": scans,
        "claims": {
            "count": len(claims),
            "ids_unique": len(set(claim_ids)) == len(claim_ids),
            "blocks": claim_blocks,
            "blocks_unique": len(set(claim_blocks)) == len(claim_blocks),
            "by_type": {
                t: sum(1 for c in claims if c.get("quote_type") == t)
                for t in sorted({c.get("quote_type") for c in claims})
            },
            "items": [
                {"id": c.get("id"), "block": c.get("block_id"), "type": c.get("quote_type"),
                 "quote": (c.get("quote") or "")[:80]}
                for c in claims
            ],
        },
        "issues": {
            "total": len(result.get("issues") or []),
            "by_code": issue_codes,
            "blockers": [
                i for i in (result.get("issues") or [])
                if i.get("severity") == "blocker"
                and i.get("status") not in ("applied", "resolved", "verified")
            ],
            "applied_records": [
                i for i in (result.get("issues") or [])
                if i.get("severity") == "blocker"
                and i.get("status") in ("applied", "resolved", "verified")
            ],
            "majors": [i for i in (result.get("issues") or []) if i.get("severity") == "major"],
            "minors": [i for i in (result.get("issues") or []) if i.get("severity") == "minor"],
        },
        "requirement_responses": rev.get("requirement_responses"),
        "chapter_requirements": req_rows,
        "length": {
            "char_count": char_count,
            "original_char_count": original_chars,
            "ratio_to_original": round(char_count / original_chars, 3),
            "word_count": rev.get("word_count"),
        },
        "open_questions": result.get("open_questions"),
        "warnings": result.get("warnings"),
        "db_check": {
            "stored_block_count": len(stored_ids),
            "matches_result": stored_ids == [b["id"] for b in blocks],
        },
    }
    REVIEW.mkdir(parents=True, exist_ok=True)
    name = f"evidence-rev{rev.get('revision')}-{str(rev.get('id'))[:8]}.json"
    (REVIEW / name).write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print("WROTE", REVIEW / name)
    print(json.dumps({
        "revision": evidence["revision"],
        "structure": {k: evidence["structure"][k] for k in (
            "match", "heading_texts", "extra", "missing", "renamed_by_other_chapter_guard", "levels")},
        "sections": per_section,
        "topic_coverage": evidence["topic_coverage"],
        "hard_issue_conclusion": evidence["hard_issue_conclusion"],
        "countermeasure_pointing": {
            "pointing_count": evidence["countermeasure_pointing"]["pointing_count"],
            "countermeasure_count": evidence["countermeasure_pointing"]["countermeasure_count"],
        },
        "scans": {k: scans[k] for k in (
            "latin_tokens", "meta_narrative", "placeholders", "absolute_or_cert", "defensive_hits",
            "multi_precision", "max_sentence_chars")},
        "issues": issue_codes,
        "blockers": len(evidence["issues"]["blockers"]),
        "claims": {k: evidence["claims"][k] for k in ("count", "ids_unique", "blocks_unique", "by_type")},
        "length": evidence["length"],
        "db_check": evidence["db_check"],
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
