"""Preflight every frozen chapter without generating text or touching a business DB."""
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BASE / 'backend'))
from app.services import document_policy, skills

context = json.loads((BASE / 'workbench/data/review-20261111/context.json').read_bytes())
skill = skills.load_skill(root=BASE / 'backend/skill_candidates/20261111-proposal-v161')
rows = []
for chapter in context['chapters']:
    title, section = chapter['title'], chapter.get('section_key')
    purpose = document_policy.kind(title, section)
    guidance = skills.select_chapter_guidance(title, skill=skill, section_key=section) if purpose != 'form' else None
    scoped = skills.generation_for_chapter(skill, title, section_key=section)
    rows.append({'title': title, 'section_key': section, 'kind': purpose,
                 'old_target_length': chapter.get('target_length'),
                 'planned_target_length': document_policy.default_target(title, section),
                 'guidance': guidance['key'] if guidance else None,
                 'method_topics': guidance.get('method_topics', []) if guidance else [],
                 'generation_brief_injected': bool(scoped['generation_brief']) if purpose != 'form' else False,
                 'prose_generation_allowed': purpose != 'form' and guidance is not None})
report = {'business_db_written': False, 'scope': 'existing frozen chapters; not a live pipeline execution',
          'skill_hash': skill['content_hash'], 'chapters': rows}
out = BASE / 'workbench/data/skill-quality-global-20261111'
out.mkdir(parents=True, exist_ok=True)
(out / 'chapter-preflight.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps(report, ensure_ascii=False, indent=2))
