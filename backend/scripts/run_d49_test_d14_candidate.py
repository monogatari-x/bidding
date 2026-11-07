"""D49: run tests/test_d14_skills.py against candidate 1.5.38 without touching the active root.

The test fixture copies Path(skills.SKILLS_DIR)/water_design_v1 at runtime, so pointing that module
constant at the candidate parent makes the suite exercise the candidate's ten cards.  The active
root (skills/) is never written.  Uses an isolated SQLite database.

The conftest defaults must be applied before importing app modules (settings are instantiated at
import time); otherwise the sub-outline LLM stays on and the test run tries the real gateway.
"""
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="bidpoc-tests-d49-"))
os.environ.setdefault("BIDPOC_DATABASE_URL", f"sqlite:///{(TMP / 'poc.db').as_posix()}")
os.environ.setdefault("BIDPOC_EXPORT_DIR", (TMP / "exports").as_posix())
os.environ.setdefault("BIDPOC_LLM_STRUCTURE_FALLBACK", "0")
os.environ.setdefault("BIDPOC_SUB_OUTLINE_LLM", "0")
os.environ.setdefault("BIDPOC_PROFESSIONAL_SECTIONAL_GENERATION", "0")
os.environ.setdefault("BIDPOC_RESEARCH_ENABLED", "0")
os.environ.setdefault("BIDPOC_STYLE_DEFENSIVE_REWRITE", "0")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

CANDIDATE_PARENT = Path(__file__).resolve().parents[1] / "var/quality/s2-implementation-2026-10-29/candidate-1.5.38"
assert (CANDIDATE_PARENT / "water_design_v1/manifest.yaml").exists()
skills.SKILLS_DIR = CANDIDATE_PARENT

import pytest

code = pytest.main(["tests/test_d14_skills.py", "-q", "--no-header", "-p", "no:cacheprovider"])
print("PYTEST_EXIT", code)
raise SystemExit(int(code))
