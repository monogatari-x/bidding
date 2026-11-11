"""Run the same independent review and basis checks on a frozen, local draft."""
import argparse
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

BASE = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BASE / 'backend'))
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('draft')
args = parser.parse_args()
draft_path = BASE / args.draft
os.environ['BIDPOC_DATABASE_URL'] = 'sqlite:///' + str(draft_path.parent / 'unused.db').replace('\\', '/')
from app.llm import quality_client
from app.services import chapter_generation as cg, professional_checks, proposal_quality, skills

frozen = BASE / 'workbench/data/review-20261111'
context = json.loads((frozen / 'context.json').read_bytes())
chapter_data = json.loads((frozen / 'chapter.json').read_bytes())
chapter = SimpleNamespace(**chapter_data['chapter'])
snapshot = chapter_data['revisions'][-1]['input_snapshot']
facts = [SimpleNamespace(**f) for f in context['facts'] if f['id'] in snapshot['fact_revision_ids']]
requirements = [SimpleNamespace(**r) for r in context['requirements'] if r['id'] in chapter.requirement_revision_ids]
evidence = [SimpleNamespace(**s) for s in context['sources'] if s['id'] in snapshot['source_block_ids']]
skill = skills.load_skill(root=BASE / 'backend/skill_candidates/20261111-proposal-v161')
draft = json.loads(draft_path.read_bytes())
cg._chapter_validator(draft)
findings, usage = proposal_quality.audit(quality_client(), chapter, draft['blocks'], facts, requirements, evidence, skill=skill)
standards = professional_checks.standards_issues(chapter, draft['blocks'], draft.get('claims', []), evidence, skill=skill, as_of=snapshot['as_of'])
report = {'review_skill_hash': skill['content_hash'], 'word_count': cg._word_count(draft['blocks']),
          'format_valid': True, 'standard_basis_issues': standards, 'quality_findings': findings['findings'],
          'usage': usage, 'business_db_written': False, 'production_pipeline_executed': False,
          'release_approved': False}
draft_path.with_name(draft_path.stem + '-integrated-review.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps(report, ensure_ascii=False, indent=2))
