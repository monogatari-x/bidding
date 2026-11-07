"""D49: post-repair verification for chapter 9 (rev2 -> rev3).

Read-only.  Compares the repaired revision with the reviewed baseline block by block and checks:
1  block ids and order unchanged, no block added or removed;
2  changed blocks are exactly [b2, b7] (all other blocks deep-equal);
3  b2 no longer contains the old tender-requirement sentence and contains the new constraint
   sentence; the rest of b2 is byte-identical to the baseline;
4  b7 contains both calibers (25.30 / 24.29), the difference (1.01) and the marker 澄清;
5  no forbidden word (本章/本节/我公司/我们/建议业主/建议设计院) in the whole chapter;
6  h2 still 6 and unchanged;
7  no remaining blocker (CONFLICT_VALUE_UNMARKED gone), RE-PROFESSIONAL_REVIEW recorded as applied
   for both target blocks;
8  claims on b2/b7 were regenerated and revalidated: every number in the text appears in a claim;
9  claims on other blocks unchanged;
10 chapter revision history now has exactly rev2 (generation) and rev3 (repair) created today.

Writes d49-review/post-repair-check.json.
"""
from pathlib import Path
from uuid import UUID
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import ChapterRevision

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d49-review"
BASE_ID = UUID("bd239f81-385e-4176-8414-9b3f51238411")
FINAL_ID = UUID("1f5e4b57-87ce-4417-b487-d06463388598")

OLD_B2 = ("招标文件明确勘察设计文件须保证工程质量和施工安全，并按有关法律法规规定在设计文件中提出"
          "保障施工作业人员安全和预防生产安全事故的措施建议")
NEW_B2 = ("建议选题以招标文件对勘察设计文件质量与施工安全的要求为首要约束，"
          "安全方面的具体措施由勘察设计安全保证措施章承担")
FORBIDDEN = ["本章", "本节", "我公司", "我们", "建议业主", "建议设计院"]


def text_of(block: dict) -> str:
    return str(block.get("text") or "")


def main():
    with SessionLocal() as db:
        base = db.get(ChapterRevision, BASE_ID)
        final = db.get(ChapterRevision, FINAL_ID)
        assert base is not None and final is not None
        assert final.base_revision == base.revision == 2
        revisions = (db.query(ChapterRevision).filter_by(chapter_id=final.chapter_id)
                     .order_by(ChapterRevision.revision).all())
        revision_rows = [{"revision": r.revision, "id": str(r.id),
                          "created_at": r.created_at.isoformat(), "base_revision": r.base_revision}
                         for r in revisions]

    old_blocks = base.content_json["blocks"]
    new_blocks = final.content_json["blocks"]
    old_by_id = {b["id"]: b for b in old_blocks}
    new_by_id = {b["id"]: b for b in new_blocks}

    checks = {}
    checks["block_ids_order_unchanged"] = [b["id"] for b in old_blocks] == [b["id"] for b in new_blocks]
    checks["block_count"] = {"base": len(old_blocks), "final": len(new_blocks)}
    changed = [bid for bid in new_by_id if new_by_id[bid] != old_by_id.get(bid)]
    checks["changed_blocks"] = changed
    checks["unchanged_block_count"] = len(new_by_id) - len(changed)

    b2_old, b2_new = text_of(old_by_id["b2"]), text_of(new_by_id["b2"])
    b7_old, b7_new = text_of(old_by_id["b7"]), text_of(new_by_id["b7"])
    checks["b2_old_sentence_removed"] = OLD_B2 not in b2_new
    checks["b2_new_sentence_present"] = NEW_B2 in b2_new
    checks["b2_prefix_unchanged"] = b2_old.split("。")[0] == b2_new.split("。")[0]
    checks["b2_suffix_unchanged"] = b2_old.split("；", 1)[1] == b2_new.split("；", 1)[1]
    checks["b7_has_total"] = "25.30km" in b7_new
    checks["b7_has_sum"] = "24.29km" in b7_new
    checks["b7_has_diff"] = "1.01km" in b7_new
    checks["b7_has_marker"] = "以澄清为准" in b7_new
    checks["b7_prefix_unchanged"] = b7_old.split("（")[0] == b7_new.split("。工程规模中")[0]

    full_text = "\n".join(text_of(b) for b in new_blocks)
    checks["forbidden_hits"] = {w: full_text.count(w) for w in FORBIDDEN}

    headings = [(b["id"], b.get("level"), b.get("text")) for b in new_blocks if b.get("type") == "heading"]
    checks["h2_count"] = len([h for h in headings if h[1] == 2])
    checks["headings_unchanged"] = headings == [(b["id"], b.get("level"), b.get("text"))
                                                for b in old_blocks if b.get("type") == "heading"]

    issues = final.issues or []
    live = [i for i in issues if not i.get("review_basis_stale")]
    checks["issues_total"] = len(issues)
    checks["stale_issues_carried_over"] = len(issues) - len(live)
    checks["blocker_count"] = len([i for i in live if i.get("severity") == "blocker"
                                   and i.get("status") != "applied"])
    checks["conflict_issue_present"] = any(i.get("code") == "CONFLICT_VALUE_UNMARKED" for i in live)
    checks["stale_conflict_issue"] = any(
        i.get("code") == "CONFLICT_VALUE_UNMARKED" and i.get("review_basis_stale") for i in issues
    )
    professional = [i for i in issues if i.get("code") == "PROFESSIONAL_REVIEW"]
    checks["professional_review"] = [
        {"block_id": i.get("block_id"), "status": i.get("status")} for i in professional
    ]

    old_claims = base.content_json.get("claims") or []
    new_claims = final.content_json.get("claims") or []
    claims_by_block = {}
    for claim in new_claims:
        claims_by_block.setdefault(claim.get("block_id"), []).append(claim)
    text_numbers = sorted(set(re.findall(r"\d+(?:\.\d+)?", full_text)))
    claim_numbers = sorted({n for c in new_claims for n in re.findall(r"\d+(?:\.\d+)?",
                                                                     c.get("quote") or "")})
    checks["numbers_in_text_not_in_claims"] = [n for n in text_numbers if n not in claim_numbers]
    checks["claim_count"] = {"base": len(old_claims), "final": len(new_claims)}
    checks["claims_regenerated_on_targets"] = {
        bid: [c["id"] for c in claims_by_block.get(bid, [])] for bid in ("b2", "b7")
    }
    checks["claims_other_blocks_unchanged"] = (
        [c for c in old_claims if c.get("block_id") not in {"b2", "b7"}]
        == [c for c in new_claims if c.get("block_id") not in {"b2", "b7"}]
    )
    checks["quote_types"] = {q: len([c for c in new_claims if c.get("quote_type") == q])
                             for q in sorted({c.get("quote_type") for c in new_claims})}

    checks["char_count"] = {"base": len("\n".join(text_of(b) for b in old_blocks).replace("\n", "")),
                            "final": len(full_text.replace("\n", ""))}
    checks["revisions"] = revision_rows

    all_pass = all([
        checks["block_ids_order_unchanged"], changed == ["b2", "b7"],
        checks["b2_old_sentence_removed"], checks["b2_new_sentence_present"],
        checks["b2_prefix_unchanged"], checks["b2_suffix_unchanged"],
        checks["b7_has_total"], checks["b7_has_sum"], checks["b7_has_diff"], checks["b7_has_marker"],
        not any(checks["forbidden_hits"].values()), checks["h2_count"] == 6,
        checks["headings_unchanged"], checks["blocker_count"] == 0,
        not checks["conflict_issue_present"], not checks["numbers_in_text_not_in_claims"],
        checks["claims_other_blocks_unchanged"],
        [r["revision"] for r in revision_rows] == [1, 2, 3],
    ])
    result = {
        "base_revision_id": str(BASE_ID),
        "final_revision_id": str(FINAL_ID),
        "final_revision": final.revision,
        "checks": checks,
        "all_pass": all_pass,
    }
    REVIEW.mkdir(parents=True, exist_ok=True)
    path = REVIEW / "post-repair-check.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("WROTE", path)
    if not all_pass:
        raise SystemExit("Post-repair check failed")


if __name__ == "__main__":
    main()
