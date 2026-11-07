"""Test the exact frozen R1 package in isolated SQLite or a named test PG schema."""
from pathlib import Path
import argparse
import os
import re
import shutil
import sys
import tempfile
p = argparse.ArgumentParser()
p.add_argument('--postgres-schema')
args = p.parse_args()
base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base))
temp = Path(tempfile.mkdtemp(prefix='bidpoc-r1-'))
if args.postgres_schema:
    from sqlalchemy import create_engine, text
    assert re.fullmatch(r'gpt_r1_[a-z0-9_]+', args.postgres_schema)
    url = os.environ.get('BIDPOC_DATABASE_URL', '')
    assert url.startswith('postgresql') and url.endswith('_test')
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text('CREATE SCHEMA IF NOT EXISTS ' + args.postgres_schema))
    engine.dispose()
    os.environ['BIDPOC_DATABASE_URL'] = url + '?options=-csearch_path%3D' + args.postgres_schema
else:
    os.environ['BIDPOC_DATABASE_URL'] = 'sqlite:///' + (temp / 'test.db').as_posix()
os.environ['BIDPOC_EXPORT_DIR'] = str(temp / 'exports')
for flag in ('LLM_STRUCTURE_FALLBACK', 'SUB_OUTLINE_LLM', 'PROFESSIONAL_SECTIONAL_GENERATION', 'RESEARCH_ENABLED', 'STYLE_DEFENSIVE_REWRITE', 'GENERATION_EVIDENCE_REVIEW'):
    os.environ['BIDPOC_' + flag] = '0'
from app.services import skills
source = base / 'var/quality/s2-implementation-2026-10-29/r1-release/package'
package = skills.load_skill(root=source)
assert package['version'] == '1.6.0' and package['status'] == 'released'
before = package['content_hash']
shutil.copytree(package['root'], temp / 'skills/water_design_v1')
skills.SKILLS_DIR = temp / 'skills'
import pytest
code = pytest.main(['tests', '-q', '-p', 'no:cacheprovider'])
assert skills.load_skill(root=source)['content_hash'] == before
print('R1', '1.6.0', 'PYTEST_EXIT', code, 'FROZEN_HASH_UNCHANGED', True)
raise SystemExit(int(code))
