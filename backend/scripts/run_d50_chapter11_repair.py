"""D50: the single micro professional_repair pass on chapter 11 (rev 1 -> rev 2).

Seven blocks, all wording-level: remove first-person wording (我单位), remove the defensive
"按招标文件载明" phrasing while keeping the 30-day limit and adding its start-date basis, replace
two absolute claims with checkable wording, and replace "施工图" (a stage outside the purchased scope,
recorded as a SCOPE_INFLATION blocker) with "设计文件".

Both planned texts were checked first by verify_d50_repair_precheck.py
(evidence: d50-review/forbidden-precheck-repair.json); this script refuses to run if that pre-check
did not pass or was run against another base revision.  Skill = frozen 1.5.39.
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
BASE = "f36a152d-8d66-44d4-8a03-164b7466238e"

FINDINGS = {
    "b2": (
        "只把本块中的“我单位”改为“投标人”，其余文字（包括“上述事项与招标文件通用合同条款第10.3条"
        "载明的配合服务内容对应，不扩展至勘察设计合同未购买的其他阶段成果”）逐字保留，不改数字、"
        "不改句式、不新增内容。"
    ),
    "b3": (
        "只把本块中的“我单位项目负责人”改为“项目负责人”，其余文字逐字保留，不新增内容。"
    ),
    "b4": (
        "只改写本块第一句为：“勘察设计服务期限为30日，自开始勘察设计通知载明的日期起算，"
        "用于完成勘察设计文件编制与提交。” 其后的“文件提交后即转入施工配合阶段。施工配合阶段的启动"
        "以发包人发出的施工通知或现场服务需求为条件，由项目负责人统一调度专业负责人和设计人员到场，"
        "两个阶段在人员安排上分别组织、互不挤占。”逐字保留；不得写“按招标文件载明”，不得改动 30 日，"
        "不得新增其他时限数字。"
    ),
    "b10": (
        "只把本块中的“确保服务不因人员变动出现断档”改为“避免服务因人员变动出现断档”，"
        "其余文字逐字保留。"
    ),
    "b15": (
        "只把本块中的“确保紧急事项能够找到受理岗位”改为“使紧急事项能够找到受理岗位”，"
        "其余文字逐字保留，不得新增时限数字。"
    ),
    "b17": (
        "只把本块中的“我单位受理后”改为“投标人受理后”，其余文字逐字保留。"
    ),
    "b20": (
        "只把本块中的“变更涉及已交付施工图的，在变更文件中注明替代关系和作废范围，防止现场误用旧图。”"
        "改为“变更涉及已交付设计文件的，在变更文件中注明替代关系和作废范围，防止现场误用旧版文件。”"
        "本块其余文字逐字保留；不得再出现“施工图”三个字，不得新增内容。"
    ),
}
FORBIDDEN = {
    "b2": ["我公司", "我们", "我单位", "本章", "本节", "确保", "保证"],
    "b3": ["我公司", "我们", "我单位", "本章", "本节", "确保", "保证"],
    "b4": ["我公司", "我们", "我单位", "按招标文件载明", "本章", "本节", "确保", "保证"],
    "b10": ["我公司", "我们", "我单位", "确保", "本章", "本节"],
    "b15": ["我公司", "我们", "我单位", "确保", "本章", "本节"],
    "b17": ["我公司", "我们", "我单位", "本章", "本节", "确保", "保证"],
    "b20": ["施工图", "我公司", "我们", "我单位", "本章", "本节", "确保", "保证"],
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

    run = REVIEW / (f"d50-chapter11-repair-{datetime.now().strftime('%Y%m%dT%H%M%S')}")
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
    print("REPAIR_DONE", result["revision"]["revision"], result["revision"]["id"],
          "blocks", len(blocks), "issues", len(result["issues"]), flush=True)


if __name__ == "__main__":
    main()
