"""D48: the single micro professional_repair pass on chapter 8 (rev 2 -> rev 3).

Targets exactly one block (b21) and one clause: delete the meta-narrative fragment
"，本章不重复展开" from the last sentence, keep everything else in the block byte-identical.

The forbidden phrase was first checked by verify_d48_repair_forbidden.py
(evidence: d48-review/forbidden-precheck-b21.json); this script refuses to run if that
pre-check did not pass or was run against another base revision.  Skill = frozen 1.5.37.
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
REVIEW = OUT / "d48-review"
CANDIDATE = "1.5.37"
BASE = "cedd60db-1e1d-4f99-b8a5-91c83d167da4"

FINDINGS = {
    "b21": (
        "只删除本块末句中的分句“，本章不重复展开”（连同前面的逗号，共 8 个字符）。"
        "删除后末句应为“外业作业安全与现场服务安全按安全保证措施章执行。”"
        "本块其余全部文字、标点、数字（30 日）、责任岗位、验证方式与“接口指向进度保证措施章的动态纠偏”"
        "一律逐字不动；不新增、不改写、不调整语序；本块既有 claim（c7，按服务期限30日编制任务分解计划）"
        "及其引文原样保留。"
    ),
}
FORBIDDEN = {"b21": ["本章"]}


def proxy_snapshot() -> dict:
    keys = ("HTTP_PROXY", "HTTPS_PROXY", "HTTP_PROXY", "http_proxy", "https_proxy", "ALL_PROXY",
            "all_proxy", "NO_PROXY", "no_proxy")
    return {key: os.environ.get(key) for key in keys}


def main():
    logging.basicConfig(level=logging.INFO)
    precheck = json.loads((REVIEW / "forbidden-precheck-b21.json").read_text("utf-8"))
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

    run = REVIEW / (f"d48-chapter8-repair-{datetime.now().strftime('%Y%m%dT%H%M%S')}")
    run.mkdir(parents=True)
    (run / "findings.json").write_text(
        json.dumps({"findings": FINDINGS, "forbidden_by_block": FORBIDDEN,
                    "precheck": str(REVIEW / "forbidden-precheck-b21.json")},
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
        "forbidden_precheck": str(REVIEW / "forbidden-precheck-b21.json"),
        "proxy": proxies,
        "program_hashes": {
            name: hashlib.sha256((Path(__file__).resolve().parents[1] / "app/services" / name).read_bytes()).hexdigest()
            for name in ("professional_repair.py", "chapter_repair.py", "chapter_generation.py")
        },
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("REPAIR_DONE", result["revision"]["revision"], result["revision"]["id"], run, flush=True)


if __name__ == "__main__":
    main()
