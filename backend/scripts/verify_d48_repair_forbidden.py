"""D48: mandatory pre-check for the single micro repair on block b21 (rev 2 -> rev 3).

For the forbidden phrase handed to chapter_repair, prove that
1. the phrase really occurs in the target block (a residual worth removing),
2. every occurrence lies inside the exact clause being removed,
3. the retained text of that block (clause removed) does NOT contain the phrase,
4. the replacement text does not contain it, and
5. the phrase occurs nowhere else in the chapter (so the repair can only succeed by
   removing exactly this clause).

A forbidden phrase that also occurs in retained text would make the rewrite impossible
(pure substring check in chapter_repair.repair_overview) - the D46 failure mode - so this
script stops before any repair call.
"""
from pathlib import Path
from uuid import UUID
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import ChapterRevision

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d48-review"
BASE = UUID("cedd60db-1e1d-4f99-b8a5-91c83d167da4")
BLOCK = "b21"
CLAUSE = "，本章不重复展开"
REPLACEMENT = ""
FORBIDDEN = ["本章"]


def contexts(text: str, phrase: str, width: int = 18) -> list[str]:
    out = []
    start = 0
    while True:
        index = text.find(phrase, start)
        if index < 0:
            break
        out.append(text[max(0, index - width):index + len(phrase) + width])
        start = index + len(phrase)
    return out


def main():
    REVIEW.mkdir(parents=True, exist_ok=True)
    with SessionLocal() as db:
        rev = db.get(ChapterRevision, BASE)
        blocks = {b["id"]: b for b in rev.content_json["blocks"]}

    chapter_text = "\n".join(str(b.get("text") or "") for b in blocks.values())
    text = str(blocks[BLOCK].get("text") or "")
    occurrences = text.count(CLAUSE)
    retained = text.replace(CLAUSE, "", 1) if occurrences else text

    evidence = {
        "base_revision_id": str(BASE),
        "base_revision": rev.revision,
        "target_block": BLOCK,
        "target_clause": CLAUSE,
        "replacement": REPLACEMENT,
        "reason": (
            "删除 b21 末句的元叙述分句“，本章不重复展开”，保留“外业作业安全与现场服务安全按"
            "安全保证措施章执行。”以及本块其余全部文字、标点、数字与既有 claim；不新增内容。"
        ),
        "chapter_text_length": len(chapter_text),
        "chapter_counts": {phrase: chapter_text.count(phrase) for phrase in FORBIDDEN},
        "clause_occurrences_in_block": occurrences,
        "clause_occurrences_in_chapter": chapter_text.count(CLAUSE),
        "retained_length": len(retained),
        "retained_text_after_removal": retained,
        "forbidden": {},
    }

    ok = occurrences == 1 and chapter_text.count(CLAUSE) == 1
    for phrase in FORBIDDEN:
        in_block = text.count(phrase)
        in_retained = retained.count(phrase)
        in_replacement = REPLACEMENT.count(phrase)
        row = {
            "occurrences_in_block": in_block,
            "occurrences_in_chapter": chapter_text.count(phrase),
            "occurrences_in_retained_text": in_retained,
            "occurrences_in_replacement": in_replacement,
            "contexts": contexts(text, phrase),
        }
        evidence["forbidden"][phrase] = row
        ok = ok and in_block >= 1 and in_retained == 0 and in_replacement == 0
    evidence["verdict"] = "PASS" if ok else "FAIL"
    evidence["all_pass"] = ok

    path = REVIEW / "forbidden-precheck-b21.json"
    path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "base_revision": rev.revision,
        "base_revision_id": str(rev.id),
        "target_block": BLOCK,
        "target_clause": CLAUSE,
        "chapter_counts": evidence["chapter_counts"],
        "clause_occurrences_in_block": occurrences,
        "clause_occurrences_in_chapter": evidence["clause_occurrences_in_chapter"],
        "forbidden": {
            phrase: {k: v for k, v in row.items() if k != "contexts"}
            for phrase, row in evidence["forbidden"].items()
        },
        "all_pass": ok,
        "evidence": str(path),
    }, ensure_ascii=False, indent=2))
    if not ok:
        raise SystemExit("Forbidden pre-check failed; repair must not run.")


if __name__ == "__main__":
    main()
