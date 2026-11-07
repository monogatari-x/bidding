"""D47: mandatory pre-check for the single targeted repair pass.

For every forbidden phrase the repair request hands to chapter_repair, prove that
1. the phrase really occurs in the target block (it is a residual worth removing),
2. every occurrence lies inside the exact clause being replaced, and
3. the retained text of that block (clause removed) does NOT contain the phrase.

A forbidden phrase that also occurs in retained text would make the rewrite impossible
(pure substring check in chapter_repair.py) - the D46 failure mode - so the script stops
before any repair call.
"""
from pathlib import Path
from uuid import UUID
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import ChapterRevision

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d47-review"
BASE = UUID("dbd441b3-e33f-42c8-a750-bf42678983a2")

# block -> (exact clause to replace, replacement, forbidden phrases, reason)
FINDINGS = {
    "b3": {
        "target_clause": "质量保证体系框图随本章一并提交，图中岗位与人员章所列岗位一一对应。",
        "replacement": "质量保证体系框图与人员章所列岗位一一对应。",
        "forbidden": ["随本章一并提交", "质量保证体系框图随本章一并提交"],
        "reason": "删除“随本章一并提交”的元叙述与附件承诺，只保留体系框图与人员章岗位对应的关系。",
    },
    "b10": {
        "target_clause": "核定人把关成果深度与合同要求，批准人对最终提交文件签署。",
        "replacement": "核定人把关成果深度与合同要求，最终提交文件由项目负责人签署。",
        "forbidden": ["批准人"],
        "reason": "“批准人”不在岗位质量责任矩阵内且未在人员章定义；按矩阵改为项目负责人签署对外提交文件。",
    },
    "b18": {
        "target_clause": "设备按设备章配置的测量、勘探和制图设备进场",
        "replacement": "设备按勘察设计任务需要配置测量、勘探和制图设备",
        "forbidden": ["设备章"],
        "reason": "本项目目录没有“设备章”，属悬空章节引用；改为按勘察设计任务需要配置设备。",
    },
    "b24": {
        "target_clause": "保密管理制度和涉密载体管理台账随本章提交，台账记录载体名称、编号、密级、责任人、流转和回收状态。",
        "replacement": "涉密载体管理台账按载体名称、编号、密级、责任人、流转和回收状态登记。",
        "forbidden": ["随本章提交", "保密管理制度"],
        "reason": "删除“随本章提交”的元叙述及未证明随章提交的公司制度承诺，保留台账字段。",
    },
}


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
    chapter_counts = {phrase: chapter_text.count(phrase)
                      for item in FINDINGS.values() for phrase in item["forbidden"]}

    evidence = {
        "base_revision_id": str(BASE),
        "base_revision": rev.revision,
        "chapter_text_length": len(chapter_text),
        "chapter_counts": chapter_counts,
        "blocks": {},
    }
    for block_id, item in FINDINGS.items():
        text = str(blocks[block_id].get("text") or "")
        clause = item["target_clause"]
        replacement = item["replacement"]
        occurrences = text.count(clause)
        retained = text.replace(clause, "", 1) if occurrences else text
        row = {
            "target_clause": clause,
            "replacement": replacement,
            "reason": item["reason"],
            "clause_occurrences_in_block": occurrences,
            "clause_occurrences_in_chapter": chapter_text.count(clause),
            "forbidden": {},
            "retained_length": len(retained),
            "retained_text_after_removal": retained,
        }
        ok = occurrences == 1
        for phrase in item["forbidden"]:
            in_block = text.count(phrase)
            in_retained = retained.count(phrase)
            in_replacement = replacement.count(phrase)
            row["forbidden"][phrase] = {
                "occurrences_in_block": in_block,
                "occurrences_in_chapter": chapter_text.count(phrase),
                "occurrences_in_retained_text": in_retained,
                "occurrences_in_replacement": in_replacement,
                "contexts": contexts(text, phrase),
            }
            ok = ok and in_block >= 1 and in_retained == 0 and in_replacement == 0
        row["verdict"] = "PASS" if ok else "FAIL"
        evidence["blocks"][block_id] = row

    evidence["all_pass"] = all(row["verdict"] == "PASS" for row in evidence["blocks"].values())
    path = REVIEW / "forbidden-precheck.json"
    path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "base_revision": base_info(rev),
        "chapter_counts": chapter_counts,
        "blocks": {
            bid: {
                "verdict": row["verdict"],
                "clause_occurrences_in_block": row["clause_occurrences_in_block"],
                "forbidden": {p: {k: v for k, v in d.items() if k != "contexts"}
                              for p, d in row["forbidden"].items()},
            }
            for bid, row in evidence["blocks"].items()
        },
        "all_pass": evidence["all_pass"],
        "evidence": str(path),
    }, ensure_ascii=False, indent=2))
    if not evidence["all_pass"]:
        raise SystemExit("Forbidden pre-check failed; repair must not run.")


def base_info(rev) -> dict:
    return {"revision": rev.revision, "revision_id": str(rev.id)}


if __name__ == "__main__":
    main()
