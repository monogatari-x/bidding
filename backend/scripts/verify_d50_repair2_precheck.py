"""D50: forbidden-word pre-check for the authorised micro repair (rev2 -> rev3).

Two scopes:
  1. add the 试车（试运行）配合 service item with post + response mechanism (b2 paragraph,
     b5 table cell), no new time limit, no new number;
  2. replace the internal wording 人员章 with 拟投入的勘察设计人员配置表 (b7, b10).

Rule (D47/D48/D49): before the repair runs, every replacement is checked against the text that will
be retained, so a forbidden word cannot survive in an untouched fragment.  人员章 is a new forbidden
word for this pass and must be zero in every target block after the edit.

Writes d50-review/forbidden-precheck-repair2.json; refuses to pass if any assertion fails.
"""
from pathlib import Path
from uuid import UUID
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import ChapterRevision
from app.services.chapter_generation import _block_search_text

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d50-review"
BASE = UUID("68e78887-898a-4c7d-8900-80ce227b83e1")

FORBIDDEN = ["本章", "本节", "我公司", "我们", "我单位", "确保", "保证", "必将", "施工图",
             "人员章", "24小时", "2小时", "2个工作日", "二个工作日", "3个月", "综合办公室",
             "设代处", "技术委员会", "免费", "业主", "流程图"]

EDITS = {
    "b2": {
        "old": "直至工程通过竣工验收。",
        "new": ("直至工程通过竣工验收。工程需要投产试车（试运行）时，试车配合由项目负责人按发包人"
                "通知组织相关专业负责人参加，配合现场条件核实、设计参数说明和试车问题处理，形成的"
                "记录并入服务档案。"),
        "reason": "补入试车（试运行）配合：服务事项 + 承接岗位 + 响应机制，条件句限定，不含时限",
    },
    "b5": {
        "old": "施工现场服务",
        "new": "施工现场服务（含试车、试运行配合，如有时）",
        "reason": "服务清单表中同一行单元格补入试运行配合，表头与行数不变",
    },
    "b7": {
        "old": "人员章确定的施工配合安排",
        "new": "拟投入的勘察设计人员配置表确定的施工配合安排",
        "reason": "去掉内部称谓『人员章』，改为可对外阅读的配置表指代",
    },
    "b10": {
        "old": "按人员章确定的核验与交接要求",
        "new": "按拟投入的勘察设计人员配置表确定的核验与交接要求",
        "reason": "去掉内部称谓『人员章』，改为可对外阅读的配置表指代",
    },
}


def main():
    with SessionLocal() as db:
        rev = db.get(ChapterRevision, BASE)
        assert rev is not None
        blocks = (rev.content_json or {}).get("blocks") or []
    by_id = {b["id"]: _block_search_text(b) for b in blocks}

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
            and checks["replacement_numbers"] == []
            and set(checks["retained_numbers"]) <= {"30", "10.3"}
        )
        results[block_id] = {
            "reason": edit["reason"], "old": old, "new": new,
            "retained_preview": retained[:160], "checks": checks,
        }

    all_pass = all(row["checks"]["pass"] for row in results.values())
    payload = {
        "base_revision_id": str(BASE),
        "forbidden": FORBIDDEN,
        "allowed_numbers_in_replacement": [],
        "allowed_numbers_in_retained": ["30", "10.3"],
        "edits": results,
        "all_pass": all_pass,
        "note": ("本轮新增禁词『人员章』；替换文本用『拟投入的勘察设计人员配置表』，不含该子串。"
                 "b5 为表格块，按 _block_search_text 核验；修复时只改单元格，表头与行数不变。"),
    }
    REVIEW.mkdir(parents=True, exist_ok=True)
    path = REVIEW / "forbidden-precheck-repair2.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    print("WROTE", path)
    if not all_pass:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
