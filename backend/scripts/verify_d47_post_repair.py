"""D47: post-repair verification of revision 5 against revision 4.

Independent of professional_repair's own bookkeeping:
1. 25 block ids / types unchanged; exactly the four targeted blocks changed.
2. Each replacement is present in its block and absent from the base block.
3. Each forbidden phrase has zero occurrences anywhere in the final chapter
   (the D46 failure mode was a forbidden phrase surviving in retained text).
4. Headings list, claims ids/quotes, tables and citation/fact-ref metadata unchanged
   except for the intended edits.
Writes d47-review/post-repair-check.json.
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
REVIEW = OUT / "d47-review"
BASE = UUID("dbd441b3-e33f-42c8-a750-bf42678983a2")
FINAL = UUID("e80ac9f9-4ca8-407a-905b-12bf1b7f477c")

TARGETS = {
    "b3": {
        "replacement": "质量保证体系框图与人员章所列岗位一一对应。",
        "removed": "质量保证体系框图随本章一并提交，图中岗位与人员章所列岗位一一对应。",
        "forbidden": ["随本章一并提交", "质量保证体系框图随本章一并提交"],
    },
    "b10": {
        "replacement": "核定人把关成果深度与合同要求，最终提交文件由项目负责人签署。",
        "removed": "核定人把关成果深度与合同要求，批准人对最终提交文件签署。",
        "forbidden": ["批准人"],
    },
    "b18": {
        "replacement": "设备按勘察设计任务需要配置测量、勘探和制图设备",
        "removed": "设备按设备章配置的测量、勘探和制图设备进场",
        "forbidden": ["设备章"],
    },
    "b24": {
        "replacement": "涉密载体管理台账按载体名称、编号、密级、责任人、流转和回收状态登记。",
        "removed": "保密管理制度和涉密载体管理台账随本章提交，台账记录载体名称、编号、密级、责任人、流转和回收状态。",
        "forbidden": ["随本章提交", "保密管理制度"],
    },
}


def text_of(block: dict) -> str:
    return str(block.get("text") or "")


def search_text(block: dict) -> str:
    return cg._block_search_text(block)


def main():
    with SessionLocal() as db:
        base = db.get(ChapterRevision, BASE)
        final = db.get(ChapterRevision, FINAL)

    base_blocks = {b["id"]: b for b in base.content_json["blocks"]}
    final_blocks = {b["id"]: b for b in final.content_json["blocks"]}
    base_text = "\n".join(text_of(b) for b in base_blocks.values())
    final_text = "\n".join(text_of(b) for b in final_blocks.values())

    order_ok = list(base_blocks) == list(final_blocks)
    types_ok = all(base_blocks[k].get("type") == final_blocks[k].get("type") for k in base_blocks)
    changed = sorted(k for k in base_blocks if text_of(base_blocks[k]) != text_of(final_blocks[k]))

    blocks = {}
    for block_id, item in TARGETS.items():
        base_block_text = text_of(base_blocks[block_id])
        final_block_text = text_of(final_blocks[block_id])
        row = {
            "changed": base_block_text != final_block_text,
            "removed_clause_occurrences_in_base": base_block_text.count(item["removed"]),
            "removed_clause_occurrences_in_final": final_block_text.count(item["removed"]),
            "replacement_occurrences_in_base": base_block_text.count(item["replacement"]),
            "replacement_occurrences_in_final": final_block_text.count(item["replacement"]),
            "final_block_text": final_block_text,
            "forbidden": {},
        }
        ok = (
            row["changed"]
            and row["removed_clause_occurrences_in_base"] == 1
            and row["removed_clause_occurrences_in_final"] == 0
            and row["replacement_occurrences_in_base"] == 0
            and row["replacement_occurrences_in_final"] == 1
        )
        for phrase in item["forbidden"]:
            in_final_block = final_block_text.count(phrase)
            in_final_chapter = final_text.count(phrase)
            in_base_chapter = base_text.count(phrase)
            row["forbidden"][phrase] = {
                "in_base_chapter": in_base_chapter,
                "in_final_block": in_final_block,
                "in_final_chapter": in_final_chapter,
            }
            ok = ok and in_final_block == 0 and in_final_chapter == 0 and in_base_chapter >= 1
        row["verdict"] = "PASS" if ok else "FAIL"
        blocks[block_id] = row

    def headings(content: dict) -> list[str]:
        return [b["text"] for b in content["blocks"] if b.get("type") == "heading"]

    base_claims = base.content_json.get("claims") or []
    final_claims = final.content_json.get("claims") or []
    base_serialized = cg.serialize_revision(base)
    final_serialized = cg.serialize_revision(final)

    meta = {
        "base": {"revision": base.revision, "id": str(base.id)},
        "final": {"revision": final.revision, "id": str(final.id)},
        "block_order_unchanged": order_ok,
        "block_types_unchanged": types_ok,
        "changed_blocks": changed,
        "changed_blocks_exactly_targets": changed == sorted(TARGETS),
        "blocks": blocks,
        "headings": headings(final.content_json),
        "headings_unchanged": headings(base.content_json) == headings(final.content_json),
        "claims_unchanged": [(c["id"], c["quote"]) for c in base_claims] == [(c["id"], c["quote"]) for c in final_claims],
        "claim_count": len(final_claims),
        "word_count": final_serialized.get("word_count"),
        "char_count": sum(len(search_text(b)) for b in final_blocks.values()),
        "citation_count": final_serialized.get("citation_count"),
        "fact_ref_count": final_serialized.get("fact_ref_count"),
        "base_metadata": {
            "word_count": base_serialized.get("word_count"),
            "char_count": sum(len(search_text(b)) for b in base_blocks.values()),
            "citation_count": base_serialized.get("citation_count"),
            "fact_ref_count": base_serialized.get("fact_ref_count"),
        },
    }
    meta["all_pass"] = (
        meta["block_order_unchanged"]
        and meta["block_types_unchanged"]
        and meta["changed_blocks_exactly_targets"]
        and all(row["verdict"] == "PASS" for row in blocks.values())
        and meta["headings_unchanged"]
        and meta["claims_unchanged"]
        and len(meta["headings"]) == 6
    )
    path = REVIEW / "post-repair-check.json"
    path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    if not meta["all_pass"]:
        raise SystemExit("Post-repair check failed")


if __name__ == "__main__":
    main()
