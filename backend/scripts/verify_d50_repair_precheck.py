"""D50: forbidden-word pre-check for the single planned repair of chapter 11.

Rule (D49 precedent): before the repair runs, every replacement must be checked against the text that
will be retained, so a forbidden word cannot survive in an untouched fragment or be introduced by the
new wording.

For each target block it records the exact old substring, the planned new substring, the retained
text (block minus old), and asserts:
  - the old substring occurs exactly once in the block;
  - neither the replacement nor the retained text contains a forbidden word;
  - no new digit/number appears (the only allowed numbers are the existing 30 and 10.3).

Writes d50-review/forbidden-precheck-repair.json and refuses to pass if any assertion fails.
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
REVIEW = OUT / "d50-review"
BASE = UUID("f36a152d-8d66-44d4-8a03-164b7466238e")

FORBIDDEN = ["本章", "本节", "我公司", "我们", "我单位", "确保", "保证", "必将", "施工图",
             "24小时", "2小时", "2个工作日", "二个工作日", "3个月", "综合办公室", "设代处",
             "技术委员会", "免费", "业主", "流程图"]

EDITS = {
    "b2": {
        "old": "我单位",
        "new": "投标人",
        "reason": "第一人称自述改为投标人，D50 卡片与 D44 文风要求",
    },
    "b3": {
        "old": "我单位项目负责人",
        "new": "项目负责人",
        "reason": "同一处第一人称，保留岗位名",
    },
    "b4": {
        "old": "勘察设计服务期限按招标文件载明为30日，该期限约束勘察设计文件提交前的准备工作",
        "new": "勘察设计服务期限为30日，自开始勘察设计通知载明的日期起算，用于完成勘察设计文件编制与提交",
        "reason": "去掉『按招标文件载明』的防御性套话，改为有依据的正常陈述（6.1.1 起算口径）",
    },
    "b10": {
        "old": "确保服务不因人员变动出现断档",
        "new": "避免服务因人员变动出现断档",
        "reason": "绝对化承诺改为可检查的表述",
    },
    "b15": {
        "old": "确保紧急事项能够找到受理岗位",
        "new": "使紧急事项能够找到受理岗位",
        "reason": "绝对化承诺改为可检查的表述",
    },
    "b17": {
        "old": "我单位受理后",
        "new": "投标人受理后",
        "reason": "第一人称自述改为投标人",
    },
    "b20": {
        "old": "变更涉及已交付施工图的，在变更文件中注明替代关系和作废范围，防止现场误用旧图。",
        "new": "变更涉及已交付设计文件的，在变更文件中注明替代关系和作废范围，防止现场误用旧版文件。",
        "reason": "『施工图』属合同范围外阶段（scope_lock blocker），改为『设计文件』，保持句意",
    },
}


def main():
    with SessionLocal() as db:
        rev = db.get(ChapterRevision, BASE)
        assert rev is not None
        blocks = (rev.content_json or {}).get("blocks") or []
    by_id = {b["id"]: str(b.get("text") or "") for b in blocks}

    results = {}
    for block_id, edit in EDITS.items():
        assert block_id in by_id, f"block {block_id} not found"
        text = by_id[block_id]
        old, new = edit["old"], edit["new"]
        retained = text.replace(old, "", 1) if text.count(old) == 1 else text
        checks = {
            "old_occurrences": text.count(old),
            "old_occurs_once": text.count(old) == 1,
            "replacement_forbidden_hits": [w for w in FORBIDDEN if w in new],
            "retained_forbidden_hits": [w for w in FORBIDDEN if w in retained],
            "replacement_numbers": sorted(set(re.findall(r"\d+(?:\.\d+)?", new))),
            "retained_numbers": sorted(set(re.findall(r"\d+(?:\.\d+)?", retained))),
        }
        checks["replacement_len_delta"] = len(new) - len(old)
        checks["pass"] = (
            checks["old_occurs_once"]
            and not checks["replacement_forbidden_hits"]
            and not checks["retained_forbidden_hits"]
            and set(checks["replacement_numbers"]) <= {"30"}
            and set(checks["retained_numbers"]) <= {"30", "10.3"}
        )
        results[block_id] = {
            "reason": edit["reason"], "old": old, "new": new,
            "retained_preview": retained[:120], "checks": checks,
        }

    all_pass = all(row["checks"]["pass"] for row in results.values())
    payload = {
        "base_revision_id": str(BASE),
        "forbidden": FORBIDDEN,
        "allowed_numbers_in_text": ["30", "10.3"],
        "edits": results,
        "all_pass": all_pass,
        "note": "只核对计划替换的块；未替换块保持原样，其中 b23『保密保证措施』为章节名称引用，不作绝对化承诺处理。",
    }
    REVIEW.mkdir(parents=True, exist_ok=True)
    path = REVIEW / "forbidden-precheck-repair.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    print("WROTE", path)
    if not all_pass:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
