"""D54: explicit 12-card assertion plus tests/test_d14_skills.py for candidate 1.6.1.

candidate mode points skills.SKILLS_DIR at the candidate parent, so the fixture copies the
candidate's twelve cards.  root mode runs the same candidate-specific assertion against the
active R1 root, which must fail (negative control: R1 has eleven cards and no safety card).
Uses an isolated SQLite database; the active root is never written.
"""
import os
import sys
import tempfile
from pathlib import Path

MODE = sys.argv[1] if len(sys.argv) > 1 else "candidate"
assert MODE in {"candidate", "root"}, MODE

EXPECTED = {
    "工程概况": "overview",
    "勘察设计组织机构设置及岗位职责": "org",
    "勘察设计方案": "scheme",
    "质量保证措施": "quality",
    "进度保证措施": "schedule",
    "勘察设计工作重点、难点分析": "difficulty",
    "拟投入的勘察设计人员": "personnel",
    "勘察设计质量、进度、保密等保证措施": "measures",
    "保密保证措施": "secrecy",
    "对本工程勘察设计的合理化建议": "suggestions",
    "后续服务人员安排": "followup",
    "勘察设计安全保证措施": "safety",
}

TMP = Path(tempfile.mkdtemp(prefix=f"bidpoc-tests-d54-{MODE}-"))
os.environ.setdefault("BIDPOC_DATABASE_URL", f"sqlite:///{(TMP / 'poc.db').as_posix()}")
os.environ.setdefault("BIDPOC_EXPORT_DIR", (TMP / "exports").as_posix())
for flag in ("LLM_STRUCTURE_FALLBACK", "SUB_OUTLINE_LLM", "PROFESSIONAL_SECTIONAL_GENERATION",
             "RESEARCH_ENABLED", "STYLE_DEFENSIVE_REWRITE", "GENERATION_EVIDENCE_REVIEW"):
    os.environ.setdefault("BIDPOC_" + flag, "0")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

if MODE == "candidate":
    CANDIDATE_PARENT = (Path(__file__).resolve().parents[1]
                        / "var/quality/s2-implementation-2026-10-29/candidate-1.6.1")
    assert (CANDIDATE_PARENT / "water_design_v1/manifest.yaml").exists()
    skills.SKILLS_DIR = CANDIDATE_PARENT

skill = skills.load_skill()
actual = {entry["title"]: key for key, entry in skill["chapters"].items()}
assert len(skill["chapters"]) == 12, f"expected 12 known cards, got {len(skill['chapters'])}"
assert actual == EXPECTED, (sorted(set(EXPECTED.items()) - set(actual.items())),
                            sorted(set(actual.items()) - set(EXPECTED.items())))
assert (Path(skill["root"]) / "chapters/11-safety.md").exists()
print("KNOWN_CARD_SET_OK", skill["version"], skill["status"], len(skill["chapters"]), flush=True)

import pytest

code = pytest.main(["tests/test_d14_skills.py", "-q", "--no-header", "-p", "no:cacheprovider"])
print("MODE", MODE, "HASH", skill["content_hash"], "PYTEST_EXIT", code)
raise SystemExit(int(code))
