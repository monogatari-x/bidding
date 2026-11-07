"""D54: run the full suite against the exact frozen 1.6.1 candidate in isolated stores.

SQLite uses a temp file; PostgreSQL uses only the bid_poc_test database with a dedicated
schema. The business database bid_poc is never used for tests.
"""
from pathlib import Path
import argparse
import os
import re
import shutil
import sys
import tempfile
p = argparse.ArgumentParser()
p.add_argument('--version', required=True)
p.add_argument('--postgres-schema')
p.add_argument('--targeted', action='store_true')
args = p.parse_args()
assert re.fullmatch(r'1\.6\.\d+', args.version)
base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base))
temp = Path(tempfile.mkdtemp(prefix='bidpoc-d54-package-'))
if args.postgres_schema:
    from sqlalchemy import create_engine, text
    assert re.fullmatch(r'gpt_d54_[a-z0-9_]+', args.postgres_schema)
    dburl = os.environ.get('BIDPOC_DATABASE_URL', '')
    assert dburl.startswith('postgresql') and dburl.endswith('_test')
    engine = create_engine(dburl)
    with engine.begin() as conn:
        conn.execute(text('CREATE SCHEMA IF NOT EXISTS ' + args.postgres_schema))
    engine.dispose()
    os.environ['BIDPOC_DATABASE_URL'] = dburl + '?options=-csearch_path%3D' + args.postgres_schema
else:
    os.environ['BIDPOC_DATABASE_URL'] = f"sqlite:///{(temp/'test.db').as_posix()}"
os.environ['BIDPOC_EXPORT_DIR'] = str(temp / 'exports')
for flag in ('LLM_STRUCTURE_FALLBACK', 'SUB_OUTLINE_LLM', 'PROFESSIONAL_SECTIONAL_GENERATION',
             'RESEARCH_ENABLED', 'STYLE_DEFENSIVE_REWRITE', 'GENERATION_EVIDENCE_REVIEW'):
    os.environ['BIDPOC_' + flag] = '0'
from app.services import skills
source = base / 'var/quality/s2-implementation-2026-10-29' / ('candidate-' + args.version)
before = skills.load_skill(root=source)['content_hash']
shutil.copytree(source / 'water_design_v1', temp / 'skills/water_design_v1')
skills.SKILLS_DIR = temp / 'skills'
import pytest
tests = ['tests/test_d53_safety_guidance.py', 'tests/test_d14_skills.py',
         'tests/test_d51_review_regressions.py'] if args.targeted else ['tests']
code = pytest.main(tests + ['-q', '-p', 'no:cacheprovider'])
after = skills.load_skill(root=source)['content_hash']
assert after == before
print('VERSION', args.version, 'HASH', before, 'PYTEST_EXIT', code, 'FROZEN_HASH_UNCHANGED', True)
raise SystemExit(int(code))
