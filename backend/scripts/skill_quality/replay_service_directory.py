"""Exercise live model extraction on frozen tender evidence; never writes business data."""
from pathlib import Path
from types import SimpleNamespace as S
import json
import os
import sys

BASE = Path(__file__).resolve().parents[3]
OUT = BASE / 'workbench/data/skill-fix-service-deliverables-20261111'
os.environ['BIDPOC_DATABASE_URL'] = 'sqlite:///' + str(OUT / 'unused.db').replace('\\', '/')
sys.path.insert(0, str(BASE / 'backend'))
from app.services import tender_structure as ts, outline_plan as op, skills, document_policy

context = json.loads((OUT / 'context.json').read_text('utf-8'))
pages = [ts._Page(page_no=x['page_no'], text=x['text'], printed_page=None) for x in context['sources']]
warnings = []
structure = ts._llm_assist_structure(pages, warnings)
ts._renumber(structure['scoring_sections'], kind='scoring')
ts._renumber(structure['scheme_contents'], kind='content')
structure['format_sections'] = ts._finalize_format_items(structure['format_sections'])
requirements = [S(mandatory=True, is_disqualifying=False, created_at=None, score=None, **r) for r in context['requirements']]
project = S(name='崇州市文井江镇火石沟山洪沟综合整治工程勘察设计', engineering_type='river', service_stage='勘察设计')
planned, plan_warnings = op._build_tender_outline(project, requirements, structure)
skill = skills.load_skill(root=BASE / 'backend/skill_candidates/20261111-service-deliverables-v162')
unresolved = op.preflight_skill_bindings(planned, skill)
report = {'skill_hash': skill['content_hash'], 'structure': structure, 'warnings': warnings + plan_warnings,
          'planned_chapters': [{'title': c['title'], 'level': c['level'], 'section_key': c['section_key'],
                                'kind': document_policy.kind(c['title']), 'target_length': c['target_length']} for c in planned],
          'unresolved': unresolved, 'business_db_written': False}
(OUT / 'directory-replay.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf-8')
print(json.dumps(report, ensure_ascii=False, indent=2))
assert not unresolved
assert not structure['scheme_contents'], 'Service procurement clauses must not become scheme-content requirements'
assert len(structure['scoring_sections']) >= 5
