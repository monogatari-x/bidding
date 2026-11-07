"""D46: one targeted professional_repair pass on the regenerated chapter-7 revision.

Targets only two blocks: the two un-rewritten sentence anomalies (b18) and the one
sentence that pulls the chapter-8 safety deliverable into this chapter (b31).
The structural extra section (LLM sub-outline) cannot be removed by block repair and
is recorded for the reviewer instead.  Skill = frozen candidate 1.5.35.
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
REVIEW = OUT / "d46-review"
CANDIDATE = "1.5.35"
BASE = "fee03e68-66d5-4fdb-a8ec-525694547f79"

FINDINGS = {
    "b18": (
        "删除堆叠“的”的病句与重复措辞，原有事实、数字与合同边界保持不变："
        "①“进度计划编制依据包括合同约定的服务期限、发包人提供资料的到位安排、外部审查的时间要求以及我单位可落实的人员和设备资源”"
        "改为通顺、有明确动词的表述；②“我单位原因造成的延误则按合同约定承担逾期违约责任”去掉重复的“延误按合同约定”。"
        "不得新增、删减或更换任何依据项。"
    ),
    "b31": (
        "删除末句“并按规定在设计文件中提出保障施工作业人员安全和预防生产安全事故的措施建议”："
        "安全措施建议属第 8 章内容，本章不重复。其余内容、控制要点与措辞保持不变；"
        "删除后以本段已有内容自然收束，不新增事实、数字或承诺。"
    ),
}
FORBIDDEN = {
    "b18": ["延误按合同约定", "的服务期限、发包人提供资料的到位安排、外部审查的"],
    "b31": ["生产安全事故", "作业人员安全"],
}


def main():
    logging.basicConfig(level=logging.INFO)
    candidate = json.loads((OUT / f"candidate-{CANDIDATE}.json").read_text("utf-8"))
    actual = skills.load_skill(root=Path(candidate["root"]))
    if actual["content_hash"] != candidate["content_hash"]:
        raise RuntimeError("Frozen candidate changed")

    run = REVIEW / (f"d46-chapter7-repair-{datetime.now().strftime('%Y%m%dT%H%M%S')}")
    run.mkdir(parents=True)
    (run / "findings.json").write_text(json.dumps(FINDINGS, ensure_ascii=False, indent=2), encoding="utf-8")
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
        )
        db.commit()
        result = {"revision": cg.serialize_revision(rev)}
    (run / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    blocks = result["revision"]["blocks"]
    (run / "final.txt").write_text("\n".join(cg._block_search_text(b) for b in blocks), encoding="utf-8")
    (run / "run-metadata.json").write_text(json.dumps({
        "skill_version": CANDIDATE,
        "skill_hash": candidate["content_hash"],
        "base_revision_id": BASE,
        "model": result["revision"].get("model"),
        "targets": sorted(FINDINGS),
        "program_hashes": {
            name: hashlib.sha256((Path(__file__).resolve().parents[1] / "app/services" / name).read_bytes()).hexdigest()
            for name in ("professional_repair.py", "chapter_repair.py", "chapter_generation.py")
        },
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("REPAIR_DONE", result["revision"]["revision"], result["revision"]["id"], run, flush=True)


if __name__ == "__main__":
    main()
