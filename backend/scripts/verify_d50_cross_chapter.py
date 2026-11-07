"""D50: cross-chapter sentence-similarity check (verify_d50).

Rule (task book): between chapter 11 and every other chapter of the same bid, the number of
sentence pairs whose difflib similarity is >= 0.75 must be zero; sentences shorter than 20
characters are ignored (they carry no substantive overlap).  The check runs against the latest
revision of each chapter, so it reflects the frozen document state.

It also reports, for the personnel chapter (order 6), the two stage-split paragraphs (b14/b16) and
confirms chapter 11 keeps the same stage boundary without restating the named personnel table.

Read-only.  Writes d50-review/cross-chapter-similarity.json.
"""
from pathlib import Path
from uuid import UUID
import json
import re
import sys
from difflib import SequenceMatcher

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d50-review"
PROJECT_ID = UUID("8e4b86dc-af19-460d-af71-a2fa41c3d371")
CHAPTER_ID = UUID("537a131c-208e-49dd-a30e-34ca5b553b7e")
PERSONNEL_ORDER = 6
THRESHOLD = 0.75
MIN_LEN = 20
SPLIT = re.compile(r"[。；;！!？?\n]")
PERSONNEL_TABLE_MARKERS = ("罗驰", "陈晓光", "杨长庚", "20190198928", "A202109011900316")


def sentences(blocks: list[dict]) -> list[str]:
    out = []
    for block in blocks:
        for part in SPLIT.split(str(block.get("text") or "")):
            text = re.sub(r"\s+", " ", part).strip()
            if len(text) >= MIN_LEN:
                out.append({"block_id": block.get("id"), "text": text})
    return out


def main():
    with SessionLocal() as db:
        chapters = (
            db.query(Chapter)
            .filter_by(project_id=PROJECT_ID, archived=False)
            .order_by(Chapter.order_no)
            .all()
        )
        latest = {}
        for chapter in chapters:
            rev = (
                db.query(ChapterRevision)
                .filter_by(chapter_id=chapter.id)
                .order_by(ChapterRevision.revision.desc())
                .first()
            )
            latest[chapter.order_no] = (chapter, rev)

        target_chapter, target_rev = latest[11]
        assert target_chapter.id == CHAPTER_ID, target_chapter.id
        target_sentences = sentences(target_rev.content_json.get("blocks") or [])
        target_text = "\n".join(str(b.get("text") or "") for b in target_rev.content_json["blocks"])

        per_chapter = []
        pairs = []
        for order_no, (chapter, rev) in sorted(latest.items()):
            if order_no == 11:
                continue
            other_sentences = sentences(rev.content_json.get("blocks") or [])
            chapter_pairs = []
            max_ratio = 0.0
            for a in target_sentences:
                for b in other_sentences:
                    ratio = SequenceMatcher(None, a["text"], b["text"], autojunk=False).ratio()
                    if ratio > max_ratio:
                        max_ratio = ratio
                    if ratio >= THRESHOLD:
                        chapter_pairs.append({
                            "ratio": round(ratio, 4),
                            "chapter11_block": a["block_id"],
                            "chapter11_sentence": a["text"],
                            "other_block": b["block_id"],
                            "other_sentence": b["text"],
                        })
            pairs.extend({**p, "chapter_order": order_no, "chapter_title": chapter.title}
                         for p in chapter_pairs)
            per_chapter.append({
                "order_no": order_no,
                "chapter_id": str(chapter.id),
                "title": chapter.title,
                "revision": rev.revision,
                "other_sentence_count": len(other_sentences),
                "pairs_at_or_above_threshold": len(chapter_pairs),
                "max_ratio": round(max_ratio, 4),
            })

        # intra-chapter duplicates (the original chapter had two near-duplicate paragraphs)
        intra = []
        for i, a in enumerate(target_sentences):
            for b in target_sentences[i + 1:]:
                ratio = SequenceMatcher(None, a["text"], b["text"], autojunk=False).ratio()
                if ratio >= THRESHOLD:
                    intra.append({"ratio": round(ratio, 4), "a": a, "b": b})

        personnel_chapter, personnel_rev = latest[PERSONNEL_ORDER]
        personnel_blocks = {b["id"]: str(b.get("text") or "")
                            for b in personnel_rev.content_json.get("blocks") or []}
        stage_paragraphs = {bid: personnel_blocks.get(bid, "") for bid in ("b14", "b16")}
        personnel_consistency = {
            "personnel_chapter_title": personnel_chapter.title,
            "personnel_revision": personnel_rev.revision,
            "personnel_revision_id": str(personnel_rev.id),
            "stage_paragraphs": stage_paragraphs,
            "chapter11_stage_terms": {
                "设计文件提交后": "设计文件提交后" in target_text,
                "按发包人通知/发包人通知": ("发包人通知" in target_text
                                          or "发包人" in target_text and "通知" in target_text),
                "施工配合阶段": "施工配合阶段" in target_text,
                "保持相对固定": "保持相对固定" in target_text,
                "两阶段分别组织": "分别组织" in target_text,
            },
            "restates_named_table": any(marker in target_text for marker in PERSONNEL_TABLE_MARKERS),
            "name_marker_hits": {m: target_text.count(m) for m in PERSONNEL_TABLE_MARKERS},
            "contradiction_phrases": {
                phrase: target_text.count(phrase)
                for phrase in ("服务期内保持稳定在岗", "全过程服务期限", "服务期限覆盖施工配合",
                               "设计提交期包含施工配合", "后续服务不占用")
            },
        }
        personnel_consistency["stage_split_agrees"] = (
            all(personnel_consistency["chapter11_stage_terms"].values())
            and not personnel_consistency["restates_named_table"]
            and all(v == 0 for v in personnel_consistency["contradiction_phrases"].values())
        )

    result = {
        "rule": {
            "threshold": THRESHOLD,
            "min_sentence_chars": MIN_LEN,
            "split": "。；;！!？? 与换行",
            "scope": "第11章最新修订 × 其余10章各自最新修订，逐句两两比较（difflib.SequenceMatcher）",
        },
        "chapter11": {
            "chapter_id": str(target_chapter.id),
            "title": target_chapter.title,
            "revision": target_rev.revision,
            "revision_id": str(target_rev.id),
            "sentence_count": len(target_sentences),
        },
        "per_chapter": per_chapter,
        "pairs_at_or_above_threshold": len(pairs),
        "pairs": pairs,
        "intra_chapter_pairs_at_or_above_threshold": len(intra),
        "intra_chapter_pairs": intra,
        "personnel_consistency": personnel_consistency,
        "verdict": {
            "cross_chapter_zero": len(pairs) == 0,
            "intra_chapter_zero": len(intra) == 0,
            "personnel_consistent": personnel_consistency["stage_split_agrees"],
        },
    }
    REVIEW.mkdir(parents=True, exist_ok=True)
    path = REVIEW / "cross-chapter-similarity.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in (
        "chapter11", "per_chapter", "pairs_at_or_above_threshold", "pairs",
        "intra_chapter_pairs_at_or_above_threshold", "intra_chapter_pairs",
        "personnel_consistency", "verdict")}, ensure_ascii=False, indent=2))
    print("WROTE", path)


if __name__ == "__main__":
    main()
