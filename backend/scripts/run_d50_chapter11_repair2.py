"""D50: authorised micro repair (rev2 -> rev3) — add 试车（试运行）配合 and drop the internal term 人员章.

Four targeted blocks:
  b2 paragraph  — append one conditional sentence: service item + responsible post + response mechanism,
                  no time limit, no number;
  b5 table      — same service item in the existing row's first cell; headers and 4 rows unchanged;
  b7 / b10      — replace 人员章 with 拟投入的勘察设计人员配置表.

Both planned texts were checked by verify_d50_repair2_precheck.py (evidence:
d50-review/forbidden-precheck-repair2.json); this script refuses to run if that pre-check did not pass
or was run against another base revision.  Skill = frozen 1.5.39.  One repair only.
"""
from pathlib import Path
from datetime import datetime
from uuid import UUID
import hashlib
import json
import logging
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import User
from app.services import chapter_generation as cg, professional_repair, skills

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d50-review"
CANDIDATE = "1.5.39"
BASE = "68e78887-898a-4c7d-8900-80ce227b83e1"

FINDINGS = {
    "b2": (
        "只在本块“直至工程通过竣工验收。”之后追加一句：“工程需要投产试车（试运行）时，试车配合由项目"
        "负责人按发包人通知组织相关专业负责人参加，配合现场条件核实、设计参数说明和试车问题处理，形成"
        "的记录并入服务档案。”本块其余文字逐字保留，不改数字，不新增时限，不新增其他承诺。"
    ),
    "b5": (
        "只把表格第 2 行第 1 列单元格“施工现场服务”改为“施工现场服务（含试车、试运行配合，如有时）”。"
        "表头与 4 行行数不变，其余单元格逐字保留，不新增行列，不改其他单元格。"
    ),
    "b7": (
        "只把本块中的“人员章确定的施工配合安排”改为“拟投入的勘察设计人员配置表确定的施工配合安排”，"
        "其余文字逐字保留，不新增内容。"
    ),
    "b10": (
        "只把本块中的“按人员章确定的核验与交接要求”改为“按拟投入的勘察设计人员配置表确定的核验与"
        "交接要求”，其余文字逐字保留，不新增内容。"
    ),
}
FORBIDDEN = {
    "b2": ["我公司", "我们", "我单位", "本章", "本节", "人员章", "确保", "保证",
           "24小时", "2小时", "2个工作日", "3个月", "施工图"],
    "b5": ["我公司", "我们", "我单位", "本章", "本节", "人员章", "确保", "保证", "施工图"],
    "b7": ["我公司", "我们", "我单位", "本章", "本节", "人员章", "确保", "保证"],
    "b10": ["我公司", "我们", "我单位", "本章", "本节", "人员章", "确保", "保证"],
}


def proxy_snapshot() -> dict:
    keys = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy",
            "NO_PROXY", "no_proxy")
    return {key: os.environ.get(key) for key in keys}


def main():
    logging.basicConfig(level=logging.INFO)
    precheck = json.loads((REVIEW / "forbidden-precheck-repair2.json").read_text("utf-8"))
    if not precheck.get("all_pass"):
        raise RuntimeError("Forbidden pre-check did not pass; refuse to repair")
    if precheck.get("base_revision_id") != BASE:
        raise RuntimeError("Forbidden pre-check was run against a different base revision")

    candidate = json.loads((OUT / f"candidate-{CANDIDATE}.json").read_text("utf-8"))
    actual = skills.load_skill(root=Path(candidate["root"]))
    if actual["content_hash"] != candidate["content_hash"]:
        raise RuntimeError("Frozen candidate changed")
    assert settings.database_url.endswith("/bid_poc"), settings.database_url
    proxies = proxy_snapshot()
    assert proxies["HTTP_PROXY"] == "http://192.168.1.10:8886", proxies["HTTP_PROXY"]
    assert proxies["HTTPS_PROXY"] == "http://192.168.1.10:8886", proxies["HTTPS_PROXY"]
    assert not proxies["ALL_PROXY"] and not proxies["all_proxy"], "SOCKS proxy must be cleared"
    assert "localhost" in (proxies["NO_PROXY"] or ""), proxies["NO_PROXY"]

    run = REVIEW / (f"d50-chapter11-repair2-{datetime.now().strftime('%Y%m%dT%H%M%S')}")
    run.mkdir(parents=True)
    (run / "findings.json").write_text(
        json.dumps({"findings": FINDINGS, "forbidden_by_block": FORBIDDEN,
                    "precheck": str(REVIEW / "forbidden-precheck-repair2.json")},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print("REPAIR_START", CANDIDATE, candidate["content_hash"], run, flush=True)
    with SessionLocal() as db:
        user = db.query(User).filter_by(account="alice").one()
        rev = professional_repair.repair(
            db,
            user,
            BASE,
            candidate["root"],
            FINDINGS,
            FORBIDDEN,
            checkpoint_dir=run / "checkpoints",
            expected_latest_revision_id=BASE,
        )
        db.commit()
        result = {"revision": cg.serialize_revision(rev), "issues": rev.issues or []}
    (run / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    blocks = result["revision"]["blocks"]
    (run / "final.txt").write_text("\n".join(cg._block_search_text(b) for b in blocks), encoding="utf-8")
    (run / "run-metadata.json").write_text(json.dumps({
        "skill_version": CANDIDATE,
        "skill_hash": candidate["content_hash"],
        "base_revision_id": BASE,
        "model": result["revision"].get("model"),
        "targets": sorted(FINDINGS),
        "forbidden_by_block": FORBIDDEN,
        "forbidden_precheck": str(REVIEW / "forbidden-precheck-repair2.json"),
        "proxy": proxies,
        "program_hashes": {
            name: hashlib.sha256((Path(__file__).resolve().parents[1] / "app/services" / name).read_bytes()).hexdigest()
            for name in ("professional_repair.py", "chapter_repair.py", "chapter_generation.py")
        },
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("REPAIR_DONE", result["revision"]["revision"], result["revision"]["id"],
          "blocks", len(blocks), "issues", len(result["issues"]), flush=True)


if __name__ == "__main__":
    main()
