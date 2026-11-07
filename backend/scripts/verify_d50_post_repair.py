"""D50: post-repair verification for rev3 (the authorised micro repair).

Read-only.  Compares rev2 (base) with rev3 and asserts:
  - only the four target blocks changed: b2, b5, b7, b10; block order and headings unchanged;
  - all five tables keep their headers and row counts;
  - forbidden words are zero across the whole chapter (人员章 included; 保证 only in 保密保证措施);
  - numbers in text remain exactly 30 and 10.3 — no time limit added by the repair;
  - claims stay 5, all paraphrase; requirement responses stay 6 and addressed;
  - no live blocker; personnel table is still not restated and the stage split still agrees;
  - cross-chapter similarity rerun is 0 pairs (loads cross-chapter-similarity.json).

Writes d50-review/post-repair-check.json.
"""
from pathlib import Path
from uuid import UUID
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import ChapterRevision, Chapter
from app.services.chapter_generation import _block_search_text

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d50-review"
BASE = UUID("68e78887-898a-4c7d-8900-80ce227b83e1")
FINAL = UUID("185c30d3-fed4-4e47-a24b-a71d678ad416")
TARGETS = {"b2", "b5", "b7", "b10"}
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")
CHAPTER_ID = UUID("537a131c-208e-49dd-a30e-34ca5b553b7e")
PERSONNEL_MARKERS = ("罗驰", "陈晓光", "杨长庚", "20190198928", "A202109011900316")
FORBIDDEN = ["本章", "本节", "我公司", "我们", "我单位", "确保", "必将", "施工图", "人员章",
             "24小时", "2小时", "2个工作日", "二个工作日", "3个月", "综合办公室", "设代处",
             "技术委员会", "免费", "业主", "流程图"]
CONTRADICTIONS = ("服务期内保持稳定在岗", "全过程服务期限", "服务期限覆盖施工配合",
                  "后续服务不占用", "设计提交期包含施工配合")


def main():
    with SessionLocal() as db:
        base = db.get(ChapterRevision, BASE)
        final = db.get(ChapterRevision, FINAL)
        assert base is not None and final is not None
        chapter = db.get(Chapter, CHAPTER_ID)
        assert chapter is not None
        base_blocks = base.content_json["blocks"]
        final_blocks = final.content_json["blocks"]
        table_rows_before = {b["id"]: (b.get("headers"), len(b.get("rows") or []))
                             for b in base_blocks if b.get("type") == "table"}

    before = {b["id"]: b for b in base_blocks}
    after = {b["id"]: b for b in final_blocks}
    changed = [bid for bid in before if before[bid] != after.get(bid)]
    order_equal = [b["id"] for b in base_blocks] == [b["id"] for b in final_blocks]
    headings_before = [b.get("text") for b in base_blocks if b.get("type") == "heading"]
    headings_after = [b.get("text") for b in final_blocks if b.get("type") == "heading"]
    table_shapes_unchanged = all(
        (b.get("headers"), len(b.get("rows") or [])) == table_rows_before[b["id"]]
        for b in final_blocks if b.get("type") == "table"
    )

    full_text = "\n".join(_block_search_text(b) for b in final_blocks)
    prose_text = "\n".join(_block_search_text(b) for b in final_blocks if b.get("type") != "table")
    table_numbers = sorted({n for b in final_blocks if b.get("type") == "table"
                            for row in b.get("rows") or [] for cell in row
                            for n in re.findall(r"\d+(?:\.\d+)?", str(cell))})
    forbidden_hits = {word: full_text.count(word) for word in FORBIDDEN}
    guarantee_contexts = [
        {"context": full_text[max(0, m.start() - 10):m.start() + 14],
         "compound_noun": full_text[m.start():m.start() + 4] == "保证措施"}
        for m in re.finditer("保证", full_text)
    ]
    guarantee_absolute = [g for g in guarantee_contexts if not g["compound_noun"]]
    numbers = sorted(set(re.findall(r"\d+(?:\.\d+)?", prose_text)))
    claims = final.content_json.get("claims") or []
    responses = final.content_json.get("requirement_responses") or []
    issues = final.issues or []
    live_blockers = [i for i in issues if i.get("severity") == "blocker"
                     and not i.get("review_basis_stale") and i.get("status") != "applied"]

    personnel = {
        "name_marker_hits": {m: full_text.count(m) for m in PERSONNEL_MARKERS},
        "table_row_hits": sum(1 for m in PERSONNEL_MARKERS
                              if any(m in cell for b in final_blocks if b.get("type") == "table"
                                     for row in b.get("rows") or [] for cell in row)),
        "contradiction_hits": {p: full_text.count(p) for p in CONTRADICTIONS},
        "stage_terms": {t: (t in full_text) for t in ("设计文件提交后", "发包人", "通知", "保持相对固定")},
    }
    personnel["ok"] = (
        sum(personnel["name_marker_hits"].values()) == 0
        and personnel["table_row_hits"] == 0
        and all(v == 0 for v in personnel["contradiction_hits"].values())
        and all(personnel["stage_terms"].values())
    )

    cross = json.loads((REVIEW / "cross-chapter-similarity.json").read_text("utf-8"))
    review = json.loads((REVIEW / "chapter11-review.json").read_text("utf-8"))

    checks = {
        "changed_blocks_exactly_targets": sorted(changed) == sorted(TARGETS),
        "block_order_unchanged": order_equal,
        "headings_unchanged": headings_before == headings_after,
        "heading_count_5": len([h for h in headings_after]) == 5,
        "table_shapes_unchanged": table_shapes_unchanged,
        "forbidden_zero": all(v == 0 for v in forbidden_hits.values()),
        "guarantee_only_compound_noun": len(guarantee_absolute) == 0,
        "numbers_exactly_30_and_10_3": numbers == ["10.3", "30"]
                                        and set(table_numbers) <= {"1", "2", "3"},
        "claims_5_all_paraphrase": len(claims) == 5
                                   and all(c.get("quote_type") == "paraphrase" for c in claims),
        "requirements_6_all_addressed": len(responses) == 6
                                        and all(r.get("coverage") == "addressed" for r in responses),
        "no_live_blocker": len(live_blockers) == 0,
        "personnel_consistent": personnel["ok"],
        "cross_chapter_zero": cross["verdict"]["cross_chapter_zero"],
        "intra_chapter_zero": cross["verdict"]["intra_chapter_zero"],
        "review_structure_match": review["structure"]["match"] is True,
        "review_hard_issues_zero": review["hard_issues"]["all_zero"] is True,
        "trial_run_item_present": ("试车（试运行）" in full_text and "试运行配合" in full_text),
        "internal_term_人员章_gone": full_text.count("人员章") == 0,
    }
    result = {
        "base_revision_id": str(BASE),
        "final_revision_id": str(FINAL),
        "final_revision": final.revision,
        "chapter": {"id": str(chapter.id), "title": chapter.title},
        "changed_blocks": changed,
        "targets": sorted(TARGETS),
        "block_count": len(final_blocks),
        "headings": headings_after,
        "char_count": len(full_text),
        "forbidden_hits": forbidden_hits,
        "guarantee_contexts": guarantee_contexts,
        "guarantee_absolute": guarantee_absolute,
        "numbers_in_text": numbers,
        "numbers_in_table_cells": table_numbers,
        "claims": {"count": len(claims),
                   "quote_types": sorted({c.get("quote_type") for c in claims})},
        "requirement_responses": {"count": len(responses),
                                  "coverage": sorted({r.get("coverage") for r in responses})},
        "issues": {"count": len(issues), "live_blocker_count": len(live_blockers),
                   "applied_count": len([i for i in issues if i.get("status") == "applied"]),
                   "stale_count": len([i for i in issues if i.get("review_basis_stale")])},
        "personnel_consistency": personnel,
        "cross_chapter": {"pairs": cross["pairs_at_or_above_threshold"],
                          "max_ratio": max(x["max_ratio"] for x in cross["per_chapter"]),
                          "personnel_max_ratio": [x for x in cross["per_chapter"]
                                                  if x["order_no"] == 6][0]["max_ratio"]},
        "checks": checks,
        "all_pass": all(checks.values()),
        "note": "只改 b2/b5/b7/b10；新增试车（试运行）配合句和表内限定，不含任何时限数字；人员章内部称谓已清零。",
    }
    path = REVIEW / "post-repair-check.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("WROTE", path)
    if not result["all_pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
