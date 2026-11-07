"""D47: the single targeted professional_repair pass on the regenerated chapter-7 revision.

Targets only four blocks with real residuals:
  b3  meta narrative + unsupported attachment promise ("随本章一并提交")
  b10 undefined "批准人" outside the quality-responsibility matrix
  b18 dangling "设备章" reference (no such chapter in this outline)
  b24 meta narrative + unsupported company-policy submission promise

Every forbidden phrase was first checked with verify_d47_repair_forbidden.py
(evidence: d47-review/forbidden-precheck.json); the repair refuses to run if that
pre-check did not pass.  Skill = frozen candidate 1.5.36.
"""
from pathlib import Path
from datetime import datetime
from uuid import UUID
import hashlib
import json
import logging
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User
from app.services import chapter_generation as cg, professional_repair, skills

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d47-review"
CANDIDATE = "1.5.36"
BASE = "dbd441b3-e33f-42c8-a750-bf42678983a2"

FINDINGS = {
    "b3": (
        "只改本块末句。把“质量保证体系框图随本章一并提交，图中岗位与人员章所列岗位一一对应。”"
        "改为“质量保证体系框图与人员章所列岗位一一对应。”"
        "即删除“随本章一并提交”的元叙述与附件承诺，保留框图与人员章岗位对应的关系。"
        "本块前半段岗位质量责任、全部标点、事实与承诺一律不动，不新增内容。"
    ),
    "b10": (
        "只改本块第二句末分句。把“核定人把关成果深度与合同要求，批准人对最终提交文件签署。”"
        "改为“核定人把关成果深度与合同要求，最终提交文件由项目负责人签署。”"
        "原因：“批准人”不在本块前文和岗位质量责任矩阵中，未定义；按矩阵由项目负责人签署对外提交文件。"
        "本块其余文字、校审层级表述与事实一律不动。"
    ),
    "b18": (
        "只改本块第二句中的一个分句。把“设备按设备章配置的测量、勘探和制图设备进场”"
        "改为“设备按勘察设计任务需要配置测量、勘探和制图设备”，"
        "原因：本项目目录没有“设备章”，不得引用不存在的章节。"
        "本块其余文字（人员按人员章投入、专业协同、提资安排）一律不动。"
    ),
    "b24": (
        "只改本块末句。把“保密管理制度和涉密载体管理台账随本章提交，台账记录载体名称、编号、密级、责任人、流转和回收状态。”"
        "改为“涉密载体管理台账按载体名称、编号、密级、责任人、流转和回收状态登记。”"
        "即删除“随本章提交”的元叙述与随章提交公司制度的承诺，保留台账字段。"
        "本块前两句对外接口与事件处置内容一律不动。"
    ),
}
FORBIDDEN = {
    "b3": ["随本章一并提交", "质量保证体系框图随本章一并提交"],
    "b10": ["批准人"],
    "b18": ["设备章"],
    "b24": ["随本章提交", "保密管理制度"],
}


def main():
    logging.basicConfig(level=logging.INFO)
    precheck = json.loads((REVIEW / "forbidden-precheck.json").read_text("utf-8"))
    if not precheck.get("all_pass"):
        raise RuntimeError("Forbidden pre-check did not pass; refuse to repair")
    if precheck.get("base_revision_id") != BASE:
        raise RuntimeError("Forbidden pre-check was run against a different base revision")

    candidate = json.loads((OUT / f"candidate-{CANDIDATE}.json").read_text("utf-8"))
    actual = skills.load_skill(root=Path(candidate["root"]))
    if actual["content_hash"] != candidate["content_hash"]:
        raise RuntimeError("Frozen candidate changed")

    run = REVIEW / (f"d47-chapter7-repair-{datetime.now().strftime('%Y%m%dT%H%M%S')}")
    run.mkdir(parents=True)
    (run / "findings.json").write_text(
        json.dumps({"findings": FINDINGS, "forbidden_by_block": FORBIDDEN,
                    "precheck": str(REVIEW / "forbidden-precheck.json")},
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
        "forbidden_precheck": str(REVIEW / "forbidden-precheck.json"),
        "program_hashes": {
            name: hashlib.sha256((Path(__file__).resolve().parents[1] / "app/services" / name).read_bytes()).hexdigest()
            for name in ("professional_repair.py", "chapter_repair.py", "chapter_generation.py")
        },
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("REPAIR_DONE", result["revision"]["revision"], result["revision"]["id"], run, flush=True)


if __name__ == "__main__":
    main()
