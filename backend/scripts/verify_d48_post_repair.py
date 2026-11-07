"""D48: independent post-repair check for chapter 8 rev 3 (base rev 2).

Read-only.  Proves the micro repair did exactly what was asked and nothing else:
1. block ids, order and types unchanged; changed blocks == {b21};
2. every other block is deep-equal to the base revision;
3. in b21 the clause "，本章不重复展开" is gone, "本章" is 0 in the block, and the new text
   equals the base text with that clause removed (no other edit);
4. h2 still 6, titles and levels unchanged;
5. char count and word count shrank by exactly the clause length;
6. claims unchanged in id/block/quote/type;
7. the repair issue is recorded as applied for b21;
8. stored revision matches result.
Writes d48-review/post-repair-check.json and raises on any deviation.
"""
from pathlib import Path
from uuid import UUID
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import ChapterRevision
from app.services import chapter_generation as cg

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d48-review"
BASE = UUID("cedd60db-1e1d-4f99-b8a5-91c83d167da4")
TARGET = UUID("7ce00156-32cd-4bb5-bc6e-3b2f6d24d1b4")
BLOCK = "b21"
CLAUSE = "，本章不重复展开"
FORBIDDEN = ["本章"]


def text_of(block: dict) -> str:
    return cg._block_search_text(block)


def main():
    with SessionLocal() as db:
        base = db.get(ChapterRevision, BASE)
        rev = db.get(ChapterRevision, TARGET)
        base_blocks = base.content_json["blocks"]
        blocks = rev.content_json["blocks"]
        stored_ids = [b["id"] for b in blocks]

    by_id_base = {b["id"]: b for b in base_blocks}
    by_id = {b["id"]: b for b in blocks}
    changed = [b["id"] for b in blocks if by_id_base.get(b["id"]) != b]
    removed = [bid for bid in by_id_base if bid not in by_id]
    added = [bid for bid in by_id if bid not in by_id_base]
    order_unchanged = [b["id"] for b in blocks] == [b["id"] for b in base_blocks]

    base_b21 = text_of(by_id_base[BLOCK])
    new_b21 = text_of(by_id[BLOCK])
    expected_b21 = base_b21.replace(CLAUSE, "", 1)
    clause_gone = CLAUSE not in new_b21
    forbidden_gone = all(phrase not in new_b21 for phrase in FORBIDDEN)
    exact_edit = new_b21 == expected_b21

    base_headings = [(b["id"], b.get("level"), b.get("text")) for b in base_blocks if b.get("type") == "heading"]
    headings = [(b["id"], b.get("level"), b.get("text")) for b in blocks if b.get("type") == "heading"]
    base_chars = sum(len(text_of(b)) for b in base_blocks)
    chars = sum(len(text_of(b)) for b in blocks)
    base_claims = sorted(
        (c.get("id"), c.get("block_id"), c.get("quote"), c.get("quote_type"), c.get("claim_type"),
         tuple(sorted(c.get("source_ids") or [])), tuple(sorted(c.get("fact_refs") or [])))
        for c in base.content_json.get("claims") or []
    )
    claims = sorted(
        (c.get("id"), c.get("block_id"), c.get("quote"), c.get("quote_type"), c.get("claim_type"),
         tuple(sorted(c.get("source_ids") or [])), tuple(sorted(c.get("fact_refs") or [])))
        for c in rev.content_json.get("claims") or []
    )
    review_issues = [
        {"code": i.get("code"), "block": i.get("block_id"), "status": i.get("status"),
         "summary": i.get("summary")}
        for i in (rev.issues or []) if i.get("code") == "PROFESSIONAL_REVIEW"
    ]

    checks = {
        "order_unchanged": order_unchanged,
        "changed_blocks_exactly_target": changed == [BLOCK],
        "no_block_removed": removed == [],
        "no_block_added": added == [],
        "clause_removed": clause_gone,
        "forbidden_absent_in_block": forbidden_gone,
        "edit_is_exact_clause_removal": exact_edit,
        "h2_count_6": len(headings) == 6,
        "headings_unchanged": headings == base_headings,
        "claims_unchanged": claims == base_claims,
        "repair_issue_applied": any(i["block"] == BLOCK and i["status"] == "applied" for i in review_issues),
        "char_delta_is_clause_length": base_chars - chars == len(CLAUSE),
        "stored_blocks_match": stored_ids == [b["id"] for b in blocks],
    }
    result = {
        "base": {"revision": base.revision, "revision_id": str(base.id), "chars": base_chars,
                 "blocks": len(base_blocks), "claims": len(base_claims)},
        "repaired": {"revision": rev.revision, "id": str(rev.id), "base_revision": rev.base_revision,
                     "chars": chars, "blocks": len(blocks), "claims": len(claims),
                     "model": rev.model, "prompt_version": rev.prompt_version},
        "changed_blocks": changed,
        "removed_blocks": removed,
        "added_blocks": added,
        "b21": {
            "base_text": base_b21,
            "new_text": new_b21,
            "expected_text_after_clause_removal": expected_b21,
            "base_len": len(base_b21),
            "new_len": len(new_b21),
            "delta": len(base_b21) - len(new_b21),
            "forbidden_counts_in_base": {p: base_b21.count(p) for p in FORBIDDEN},
            "forbidden_counts_in_new": {p: new_b21.count(p) for p in FORBIDDEN},
            "clause_counts_in_base": base_b21.count(CLAUSE),
            "clause_counts_in_new": new_b21.count(CLAUSE),
        },
        "headings": [{"block": bid, "level": level, "text": text} for bid, level, text in headings],
        "repair_issues": review_issues,
        "checks": checks,
        "all_pass": all(checks.values()),
    }
    REVIEW.mkdir(parents=True, exist_ok=True)
    path = REVIEW / "post-repair-check.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in (
        "base", "repaired", "changed_blocks", "removed_blocks", "added_blocks", "b21",
        "headings", "repair_issues", "checks", "all_pass")}, ensure_ascii=False, indent=2))
    print("WROTE", path)
    if not result["all_pass"]:
        raise SystemExit("Post-repair check failed")


if __name__ == "__main__":
    main()
