"""D49: the single micro professional_repair pass on chapter 9 (rev 2 -> rev 3).

Targets exactly two blocks and two clauses:
  b2 -- rewrite the tender-requirement sentence so it no longer near-verbatim repeats the safety
        chapter (measured cross-chapter similarity 0.8054 / 0.7692, rule is 0 pairs >= 0.75);
  b7 -- disclose the embankment-length conflict (total 25.30 km vs segment sum 24.29 km, diff
        1.01 km, "以澄清为准") to clear the CONFLICT_VALUE_UNMARKED blocker, splitting the long
        sentence on the way.

Both planned texts were checked first by verify_d49_repair_precheck.py
(evidence: d49-review/forbidden-precheck-repair.json); this script refuses to run if that
pre-check did not pass or was run against another base revision.  Skill = frozen 1.5.38.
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
REVIEW = OUT / "d49-review"
CANDIDATE = "1.5.38"
BASE = "bd239f81-385e-4176-8414-9b3f51238411"

FINDINGS = {
    "b2": (
        "只改写本块第二句中“招标文件明确勘察设计文件须保证工程质量和施工安全，并按有关法律法规规定"
        "在设计文件中提出保障施工作业人员安全和预防生产安全事故的措施建议，这是建议选题的首要约束”"
        "这一部分，改写为：“建议选题以招标文件对勘察设计文件质量与施工安全的要求为首要约束，"
        "安全方面的具体措施由勘察设计安全保证措施章承担”。"
        "本块第一句（三类来源）与“现行《堤防工程设计规范》（GB 50286-2013）等标准为堤防布置、断面"
        "与稳定复核提供技术依据”逐字保留；不新增其他内容，不改数字、标点与句序。"
    ),
    "b7": (
        "将括号内“（工程规模为综合治理越西河河长14.07km，疏浚平整河道13.1km，新建堤防25.30km，"
        "基础加固0.562km）”改写为独立说明：“。工程规模中，综合治理河长14.07km、疏浚平整河道13.1km、"
        "基础加固0.562km按原始来源保留；新建堤防总量25.30km与分段合计24.29km相差1.01km，"
        "属来源口径差异，以澄清为准。” 保留本块其余文字（“成果交叉复核建议采用……区域地质资料比对。”"
        "与末句“比对结果记入基础资料与勘测成果衔接对照表，差异项注明处理意见。”）逐字不动；"
        "不得写“一致/吻合/相等”，不得把该差异解释为舍入、精度或末位问题。"
    ),
}
FORBIDDEN = {
    "b2": ["本章", "本节", "我公司", "我们", "建议业主", "建议设计院"],
    "b7": ["本章", "本节", "我公司", "我们"],
}


def proxy_snapshot() -> dict:
    keys = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy",
            "NO_PROXY", "no_proxy")
    return {key: os.environ.get(key) for key in keys}


def main():
    logging.basicConfig(level=logging.INFO)
    precheck = json.loads((REVIEW / "forbidden-precheck-repair.json").read_text("utf-8"))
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

    run = REVIEW / (f"d49-chapter9-repair-{datetime.now().strftime('%Y%m%dT%H%M%S')}")
    run.mkdir(parents=True)
    (run / "findings.json").write_text(
        json.dumps({"findings": FINDINGS, "forbidden_by_block": FORBIDDEN,
                    "precheck": str(REVIEW / "forbidden-precheck-repair.json")},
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
        "forbidden_precheck": str(REVIEW / "forbidden-precheck-repair.json"),
        "proxy": proxies,
        "program_hashes": {
            name: hashlib.sha256((Path(__file__).resolve().parents[1] / "app/services" / name).read_bytes()).hexdigest()
            for name in ("professional_repair.py", "chapter_repair.py", "chapter_generation.py")
        },
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("REPAIR_DONE", result["revision"]["revision"], result["revision"]["id"], run, flush=True)


if __name__ == "__main__":
    main()
