"""D46: collect verification evidence for a generated chapter-7 revision.

Read-only.  Takes the run directory (result.json + summary.json) and writes a review
bundle into d46-review/.  Re-runnable for a repaired revision.
"""
from pathlib import Path
from uuid import UUID
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision, RequirementRevision
from app.services import chapter_generation as cg, outline_plan, topic_coverage

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d46-review"
CHAPTER_ID = UUID("58e76dd8-58d1-4f72-ad1d-55005a76ca94")
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")

LATIN_RE = re.compile(r"[A-Za-z]{2,}")
NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
SENTENCE_SPLIT_RE = re.compile(r"[。！？；]")
META_RE = re.compile(r"本章|本节将|本节主要|下面介绍|如上所述")
PLACEHOLDER_RE = re.compile(r"【待核实】|【待确认】|待补充|XX|xx")
ABSOLUTE_RE = re.compile(r"100%|百分之百|零泄密|一次审查通过|一次性通过|送省报优|认证证书")
SAFETY_RE = re.compile(r"安全(?:措施|建议)|生产安全事故|作业人员安全")
SCHEME_RE = re.compile(r"方案比选|方案比较|典型断面|结构型式比较")
DEFENSIVE_RE = re.compile(r"按招标文件载明|以.{0,8}为准|不予承诺|不承担")


def block_text(block: dict) -> str:
    if block.get("type") == "table":
        return " ".join(" ".join(str(cell) for cell in row) for row in block.get("rows") or [])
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


def theme_of(title: str) -> str:
    for name, token in (("quality", "质量"), ("schedule", "进度"), ("secrecy", "保密")):
        if token in (title or ""):
            return name
    return "other"


def scan(blocks: list[dict]) -> dict:
    texts = [block_text(b) for b in blocks if b.get("type") == "paragraph"]
    joined = "\n".join(texts)
    sentences = [s for s in SENTENCE_SPLIT_RE.split(joined) if s.strip()]
    numbers = [
        {"block": b["id"], "numbers": sorted(set(NUMBER_RE.findall(block_text(b))))}
        for b in blocks
        if NUMBER_RE.findall(block_text(b))
    ]
    return {
        "latin_tokens": sorted(set(LATIN_RE.findall(joined))),
        "numbers": numbers,
        "meta_narrative": [s for s in sentences if META_RE.search(s)],
        "placeholders": PLACEHOLDER_RE.findall(joined),
        "absolute_or_cert": ABSOLUTE_RE.findall(joined),
        "safety_advice_hits": [
            {"block": b["id"], "hit": SAFETY_RE.findall(block_text(b))}
            for b in blocks
            if SAFETY_RE.search(block_text(b))
        ],
        "scheme_comparison_hits": [
            {"block": b["id"], "hit": SCHEME_RE.findall(block_text(b))}
            for b in blocks
            if SCHEME_RE.search(block_text(b))
        ],
        "defensive_hits": [
            {"block": b["id"], "hit": DEFENSIVE_RE.findall(block_text(b))}
            for b in blocks
            if DEFENSIVE_RE.search(block_text(b))
        ],
        "role_paragraphs": [
            b["id"]
            for b in blocks
            if b.get("type") == "paragraph"
            and re.search(r"项目负责人|专业负责人|校核人|审查人|核定人|责任岗位", block_text(b))
        ],
        "max_sentence_chars": max((len(s) for s in sentences), default=0),
        "multi_precision": sorted(set(re.findall(r"\d+\.\d{3,}", joined))),
    }


def main(run_dir: str):
    run = Path(run_dir)
    result = json.loads((run / "result.json").read_text("utf-8"))
    rev = result["revision"]
    blocks = rev["blocks"]
    headings = [b for b in blocks if b.get("type") == "heading"]
    secs = sections(blocks)
    per_section = [
        {
            "heading": s["heading"]["text"],
            "heading_block": s["heading"]["id"],
            "theme": theme_of(s["heading"]["text"]),
            "paragraphs": sum(1 for b in s["blocks"] if b.get("type") == "paragraph"),
            "tables": sum(1 for b in s["blocks"] if b.get("type") == "table"),
            "chars": sum(len(block_text(b)) for b in s["blocks"]),
        }
        for s in secs
    ]
    themes: dict[str, dict] = {}
    for item in per_section:
        bucket = themes.setdefault(item["theme"], {"sections": [], "chars": 0, "paragraphs": 0, "tables": 0})
        bucket["sections"].append(item["heading"])
        bucket["chars"] += item["chars"]
        bucket["paragraphs"] += item["paragraphs"]
        bucket["tables"] += item["tables"]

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
            .filter(RequirementRevision.id.in_([UUID(str(x)) for x in chapter.requirement_revision_ids or []]))
            .all()
        )
        req_rows = [
            {
                "id": str(r.id),
                "category": r.category,
                "score": getattr(r, "score", None) or getattr(r, "points", None),
                "mandatory": getattr(r, "mandatory", None),
                "title": (r.title if hasattr(r, "title") else "") or str(r.quote or "")[:80],
            }
            for r in requirements
        ]
        coverage = outline_plan.compute_coverage(db, PROJECT_ID)
        stored = db.get(ChapterRevision, UUID(str(rev["id"])))
        stored_blocks = (stored.content_json or {}).get("blocks") if stored else None
        stored_ids = [b["id"] for b in stored_blocks or []]

    evidence = {
        "run": str(run),
        "revision": {
            "revision": rev.get("revision"),
            "revision_id": rev.get("id"),
            "base_revision": rev.get("base_revision"),
            "status": rev.get("status"),
            "blocks": len(blocks),
            "headings": len(headings),
            "paragraphs": sum(1 for b in blocks if b.get("type") == "paragraph"),
            "tables": sum(1 for b in blocks if b.get("type") == "table"),
            "word_count": rev.get("word_count"),
            "char_count": sum(len(cg._block_search_text(b)) for b in blocks),
            "claim_count": len(claims),
            "citation_count": rev.get("citation_count"),
            "fact_ref_count": rev.get("fact_ref_count"),
            "sub_outline_source": (rev.get("sub_outline") or {}).get("source"),
            "sub_outline_titles": [s.get("title") for s in (rev.get("sub_outline") or {}).get("sections") or []],
        },
        "headings": [{"block": b["id"], "level": b.get("level"), "text": b.get("text")} for b in headings],
        "sections": per_section,
        "themes": themes,
        "topic_coverage": topic_coverage.check_coverage(blocks, "勘察设计质量、进度、保密等保证措施"),
        "issues": {
            "total": len(result.get("issues") or []),
            "by_code": issue_codes,
            "blockers": [i for i in (result.get("issues") or []) if i.get("severity") == "blocker"],
        },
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
                {"id": c.get("id"), "block": c.get("block_id"), "type": c.get("quote_type"), "quote": (c.get("quote") or "")[:80]}
                for c in claims
            ],
        },
        "requirement_responses": rev.get("requirement_responses"),
        "chapter_requirements": req_rows,
        "scans": scan(blocks),
        "open_questions": result.get("open_questions"),
        "warnings": result.get("warnings"),
        "coverage": {
            "technical_total": coverage.get("technical_total"),
            "technical_covered": coverage.get("technical_covered"),
            "technical_uncovered": coverage.get("technical_uncovered"),
            "outline_source": coverage.get("outline_source"),
            "tender_structure": {
                k: v
                for k, v in (coverage.get("tender_structure") or {}).items()
                if k in {"scoring_total", "scoring_covered", "scoring_uncovered", "contents_total",
                         "contents_covered", "format_total", "format_covered"}
            },
        },
        "db_check": {
            "stored_block_count": len(stored_ids),
            "matches_result": stored_ids == [b["id"] for b in blocks],
        },
    }
    name = f"evidence-rev{rev.get('revision')}-{str(rev.get('id'))[:8]}.json"
    (REVIEW / name).write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print("WROTE", REVIEW / name)
    print(json.dumps({
        "revision": evidence["revision"],
        "headings": [h["text"] for h in evidence["headings"]],
        "themes": {k: {"chars": v["chars"], "sections": v["sections"]} for k, v in themes.items()},
        "topic_coverage": evidence["topic_coverage"],
        "issues": evidence["issues"]["by_code"],
        "blockers": len(evidence["issues"]["blockers"]),
        "claims": {k: evidence["claims"][k] for k in ("count", "ids_unique", "blocks_unique", "by_type")},
        "scans": {k: evidence["scans"][k] for k in ("latin_tokens", "numbers", "meta_narrative", "placeholders",
                                                   "absolute_or_cert", "safety_advice_hits", "scheme_comparison_hits",
                                                   "defensive_hits", "max_sentence_chars", "multi_precision")},
        "coverage": evidence["coverage"],
        "db_check": evidence["db_check"],
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
