"""Test real package content using a writable isolated copy; frozen roots stay intact."""
import argparse
import os
from pathlib import Path
import shutil
import sys
import tempfile
import re

parser=argparse.ArgumentParser(); parser.add_argument('--version',required=True); parser.add_argument('--all',action='store_true'); parser.add_argument('--postgres-schema'); args=parser.parse_args()
assert args.version in ('1.5.33','1.5.44','1.5.45','1.5.46','1.5.47','1.5.48','1.5.49','1.5.50','1.5.51','1.5.52')
base=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(base))
temp=Path(tempfile.mkdtemp(prefix='bidpoc-d51-package-'))
if args.postgres_schema:
    from sqlalchemy import create_engine, text
    assert re.fullmatch(r'gpt_d51_[a-z0-9_]+',args.postgres_schema)
    database=os.environ.get('BIDPOC_DATABASE_URL','')
    assert database.startswith('postgresql') and database.endswith('_test')
    engine=create_engine(database)
    with engine.begin() as conn:conn.execute(text('CREATE SCHEMA IF NOT EXISTS '+args.postgres_schema))
    engine.dispose()
    os.environ['BIDPOC_DATABASE_URL']=database+'?options=-csearch_path%3D'+args.postgres_schema
else:
    os.environ['BIDPOC_DATABASE_URL']=f"sqlite:///{(temp/'test.db').as_posix()}"
os.environ['BIDPOC_EXPORT_DIR']=str(temp/'exports')
for flag in ('LLM_STRUCTURE_FALLBACK','SUB_OUTLINE_LLM','PROFESSIONAL_SECTIONAL_GENERATION','RESEARCH_ENABLED','STYLE_DEFENSIVE_REWRITE','GENERATION_EVIDENCE_REVIEW'):
    os.environ['BIDPOC_'+flag]='0'
from app.services import skills
source=base/'var/quality/s2-implementation-2026-10-29'/('candidate-'+args.version)
before=skills.load_skill(root=source)['content_hash']
shutil.copytree(source/'water_design_v1',temp/'skills/water_design_v1')
skills.SKILLS_DIR=temp/'skills'
import pytest
code=pytest.main((['tests'] if args.all else ['tests/test_d14_skills.py'])+['-q','-p','no:cacheprovider'])
assert skills.load_skill(root=source)['content_hash']==before
print('VERSION',args.version,'PYTEST_EXIT',code,'FROZEN_HASH_UNCHANGED',True)
raise SystemExit(int(code))
