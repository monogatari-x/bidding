"""D49: forbidden-word and deterministic pre-check before the single repair pass.

The repair targets two blocks of chapter 9 rev2:
  b2  -- rewrite the tender-requirement sentence so it no longer near-verbatim repeats the safety
         chapter (cross-chapter similarity 0.8054 with the live safety chapter, 0.7692 with the
         archived one; the rule is 0 pairs >= 0.75);
  b7  -- disclose the embankment-length conflict (total 25.30 km vs segment sum 24.29 km, diff
         1.01 km, "以澄清为准") so the CONFLICT_VALUE_UNMARKED blocker clears, and split the long
         sentence so no sentence exceeds 150 chars.

Checks (all must pass before any LLM call):
1  base revision is rev2 and both target blocks exist;
2  each anchor substring occurs exactly once in its block;
3  the planned text contains no forbidden word (本章/本节/我公司/我们/建议业主/建议设计院);
4  the rest of the chapter (all other blocks) is unchanged and contains none of those words;
5  every sentence of the planned blocks is <= 150 chars;
6  consistency_rules.detect_unmarked_conflicts returns [] for the planned full text;
7  cross-chapter similarity of every planned b2/b7 sentence against the latest revision of every
   other chapter is < 0.75.

Writes d49-review/forbidden-precheck-repair.json.
"""
from pathlib import Path
from uuid import UUID
from difflib import SequenceMatcher
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision, FactRevision
from app.services import consistency_rules

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d49-review"
CHAPTER_ID = UUID("f4ace8c4-b2f6-46b3-baf8-8a6858e826cb")
BASE_ID = UUID("bd239f81-385e-4176-8414-9b3f51238411")
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")

FORBIDDEN = ["本章", "本节", "我公司", "我们", "建议业主", "建议设计院"]

B2_OLD = ("招标文件明确勘察设计文件须保证工程质量和施工安全，并按有关法律法规规定在设计文件中提出"
          "保障施工作业人员安全和预防生产安全事故的措施建议，这是建议选题的首要约束")
B2_NEW = ("建议选题以招标文件对勘察设计文件质量与施工安全的要求为首要约束，"
          "安全方面的具体措施由勘察设计安全保证措施章承担")

B7_OLD = ("（工程规模为综合治理越西河河长14.07km，疏浚平整河道13.1km，新建堤防25.30km，"
          "基础加固0.562km）")
B7_NEW = ("。工程规模中，综合治理河长14.07km、疏浚平整河道13.1km、基础加固0.562km按原始来源保留；"
          "新建堤防总量25.30km与分段合计24.29km相差1.01km，属来源口径差异，以澄清为准。")


def block_text(block: dict) -> str:
    return str(block.get("text") or "")


def sentences(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"[。；;！!？?\n]", text) if p.strip()]


def main():
    with SessionLocal() as db:
        base = db.get(ChapterRevision, BASE_ID)
        assert base is not None and base.chapter_id == CHAPTER_ID
        assert base.revision == 2, base.revision
        blocks = [dict(b) for b in (base.content_json or {})["blocks"]]
        fact_ids = [UUID(x) for x in (base.input_snapshot or {}).get("fact_revision_ids") or []]
        facts = db.query(FactRevision).filter(FactRevision.id.in_(fact_ids)).all()
        other_rows = []
        for chapter in db.query(Chapter).filter_by(project_id=PROJECT_ID).all():
            if chapter.id == CHAPTER_ID:
                continue
            rev = (db.query(ChapterRevision).filter_by(chapter_id=chapter.id)
                   .order_by(ChapterRevision.revision.desc()).first())
            if rev is None:
                continue
            for block in (rev.content_json or {}).get("blocks") or []:
                for sentence in sentences(block_text(block)):
                    if len(sentence) >= 20:
                        other_rows.append((chapter.title, str(chapter.archived), sentence))

    by_id = {b["id"]: b for b in blocks}
    assert "b2" in by_id and "b7" in by_id

    checks = {}
    b2 = block_text(by_id["b2"])
    b7 = block_text(by_id["b7"])
    checks["b2_anchor_occurrences"] = b2.count(B2_OLD)
    checks["b7_anchor_occurrences"] = b7.count(B7_OLD)
    assert checks["b2_anchor_occurrences"] == 1, checks
    assert checks["b7_anchor_occurrences"] == 1, checks

    planned_b2 = b2.replace(B2_OLD, B2_NEW)
    planned_b7 = b7.replace(B7_OLD, B7_NEW)
    planned = dict(by_id)
    planned["b2"] = dict(by_id["b2"], text=planned_b2)
    planned["b7"] = dict(by_id["b7"], text=planned_b7)

    forbidden_hits = {
        "b2": [w for w in FORBIDDEN if w in planned_b2],
        "b7": [w for w in FORBIDDEN if w in planned_b7],
        "other_blocks": sorted({w for b in blocks if b["id"] not in {"b2", "b7"}
                                for w in FORBIDDEN if w in block_text(b)}),
    }
    checks["forbidden_hits"] = forbidden_hits
    assert all(not v for v in forbidden_hits.values()), forbidden_hits

    checks["b2_sentence_lengths"] = [len(s) for s in sentences(planned_b2)]
    checks["b7_sentence_lengths"] = [len(s) for s in sentences(planned_b7)]
    assert max(checks["b2_sentence_lengths"]) <= 150, checks["b2_sentence_lengths"]
    assert max(checks["b7_sentence_lengths"]) <= 150, checks["b7_sentence_lengths"]

    numeric = consistency_rules.check_numeric_consistency(facts)
    planned_texts = [(b["id"], block_text(b)) for b in planned.values()]
    conflicts = consistency_rules.detect_unmarked_conflicts(planned_texts, numeric)
    checks["conflict_issues_after_plan"] = conflicts
    assert not conflicts, conflicts

    similarities = []
    for bid in ("b2", "b7"):
        for sentence in sentences(block_text(planned[bid])):
            if len(sentence) < 20:
                continue
            for title, archived, other in other_rows:
                ratio = SequenceMatcher(None, sentence, other).ratio()
                if ratio >= 0.70:
                    similarities.append({"block": bid, "sentence": sentence,
                                         "other_chapter": title, "other_archived": archived,
                                         "other_sentence": other, "ratio": round(ratio, 4)})
    checks["max_similarity"] = max((s["ratio"] for s in similarities), default=0.0)
    checks["pairs_over_075"] = [s for s in similarities if s["ratio"] >= 0.75]
    checks["pairs_over_070"] = sorted(similarities, key=lambda s: -s["ratio"])
    assert not checks["pairs_over_075"], checks["pairs_over_075"]

    result = {
        "base_revision_id": str(BASE_ID),
        "base_revision": base.revision,
        "targets": ["b2", "b7"],
        "forbidden_words": FORBIDDEN,
        "b2_old": B2_OLD,
        "b2_new": B2_NEW,
        "b7_old": B7_OLD,
        "b7_new": B7_NEW,
        "checks": checks,
        "all_pass": True,
    }
    REVIEW.mkdir(parents=True, exist_ok=True)
    path = REVIEW / "forbidden-precheck-repair.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("WROTE", path)


if __name__ == "__main__":
    main()
