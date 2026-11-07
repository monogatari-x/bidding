"""Fresh read-only checks plus review extracts; never substitute for text acceptance."""
from copy import deepcopy
from pathlib import Path
from uuid import UUID
import argparse
import hashlib
import json
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app.config import settings
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision, FactRevision, Project, RequirementRevision
from app.services import chapter_generation as cg, skills, consistency_rules, scope_lock, generation_style_review
from app.services.professional_repair import review_evidence
from app.services.org_diagram import validate_org_table
from app.services.method_assets import validate_frozen

p = argparse.ArgumentParser()
p.add_argument('run', type=Path)
p.add_argument('--revision-id')
p.add_argument('--tag', default='inspection')
args = p.parse_args()
assert args.tag.replace('-', '').isalnum()
out = args.run / (args.tag + '.json')
assert not out.exists()
assert settings.database_url.split('?')[0].endswith('/bid_poc')
meta = json.loads((args.run / 'metadata.json').read_text('utf-8'))
skill = skills.load_skill(root=Path('var/quality/s2-implementation-2026-10-29') / ('candidate-' + meta['version']))
assert skill['content_hash'] == meta['hash']
rid = args.revision_id or json.loads((args.run / 'result.json').read_text('utf-8'))['revision']['id']
with SessionLocal() as db:
    db.execute(text('SET TRANSACTION READ ONLY'))
    r = db.get(ChapterRevision, UUID(rid))
    ch = db.get(Chapter, r.chapter_id)
    project = db.get(Project, ch.project_id)
    snap = r.input_snapshot
    facts = db.query(FactRevision).filter(FactRevision.id.in_([UUID(i) for i in snap['fact_revision_ids']])).all()
    reqs = db.query(RequirementRevision).filter(RequirementRevision.id.in_([UUID(i) for i in snap['requirement_revision_ids']])).all()
    evidence, _ = review_evidence(db, project.id, snap['source_block_ids'], [], snap['as_of'])
    blocks = r.content_json['blocks']; claims = r.content_json.get('claims', [])
    claim_issues = []
    cg._normalize_claims(deepcopy(claims), blocks, {str(b.id) for b in evidence}, {str(f.id) for f in facts}, claim_issues,
        source_texts={str(b.id): cg._normalize_ws(b.text or '') for b in evidence},
        fact_texts={str(f.id): cg._normalize_ws(f.quote or f.value or '') for f in facts},
        fact_source_map={str(f.id): [str(x) for x in f.source_ids or []] for f in facts})
    numeric = consistency_rules.check_numeric_consistency(facts); derived = {}
    for item in numeric:
        values = [item.get('sum'), item.get('diff'), item['total'].get('value'),
                  f"{float(item.get('relative_diff') or 0)*100:.2f}", f"{float(item.get('relative_diff') or 0)*100:.1f}"] + [c.get('value') for c in item['components']]
        nums = {cg._normalize_number(n) for v in values if v for n in cg._numbers_in(str(v))}
        for v in [item['total']] + item['components']: derived.setdefault(v['fact_id'], set()).update(nums)
    allowed = cg._allowed_number_corpus(reqs, facts, evidence, project, ch)
    for nums in derived.values(): allowed |= nums
    unsupported = cg._sanitize_numbers(deepcopy(blocks), deepcopy(claims), facts, evidence, allowed, [], [], consistency_numbers_by_fact=derived)
    errors = []; tables = []
    for b in blocks:
        try:
            if b['type'] == 'table':
                validate_org_table(b)
                if '岗位' in b.get('headers', []) and '上级岗位' in b.get('headers', []): tables.append(b)
            if b['type'] in ('diagram', 'equation'): validate_frozen(b)
        except ValueError as exc: errors.append({'block_id': b['id'], 'error': str(exc)})
    normalize = lambda value: re.sub(r'技术作业人员', '技术人员', re.sub(r'\s+|/', '', str(value)))
    role_context = snap.get('organization_role_context') or {}
    table_text = normalize(' '.join(cg._block_search_text(b) for b in tables))
    missing_roles = [row['岗位'] for row in role_context.get('roles', []) if normalize(row['岗位']) not in table_text]
    profile = __import__('yaml').safe_load((skill['root'] / 'organization_sections.yaml').read_text('utf-8')) if (skill['root'] / 'organization_sections.yaml').exists() else []
    headings = [b['text'] for b in blocks if b['type'] == 'heading' and b.get('level') == 2]
    expected = [s['title'] for s in profile]
    duties = []
    for i, b in enumerate(blocks):
        if b['type'] != 'heading' or b.get('level') != 3: continue
        end = next((j for j in range(i+1, len(blocks)) if blocks[j]['type'] == 'heading'), len(blocks))
        duties.append({'title': b['text'], 'block_ids': [x['id'] for x in blocks[i+1:end]],
                       'text': '\n'.join(cg._block_search_text(x) for x in blocks[i+1:end])})
    checks = {'claim_issues': claim_issues, 'unsupported_numbers': unsupported,
              'unmarked_conflicts': consistency_rules.detect_unmarked_conflicts([(b['id'], cg._block_search_text(b)) for b in blocks], numeric),
              'scope_issues': scope_lock.detect_scope_inflation(blocks, scope_lock.scope_facts(facts), project_stage=project.service_stage),
              'table_asset_errors': errors, 'missing_org_table': not bool(tables), 'missing_roles': missing_roles,
              'profile_structure_mismatch': bool(profile and expected != headings),
              'duplicate_claim_ids': len(claims) != len({c['id'] for c in claims}),
              'configured_style_hits': generation_style_review.hits(blocks, skills.generation_for_chapter(skill, ch.title, section_key=ch.section_key)['generation_review_phrases']),
              'active_blockers': [i for i in r.issues or [] if i.get('severity') == 'blocker' and i.get('status') != 'verified']}
    record = {'revision_id': str(r.id), 'revision': r.revision, 'model': r.model,
        'body_sha256': hashlib.sha256(json.dumps(blocks, ensure_ascii=False, sort_keys=True).encode()).hexdigest(),
        'needs_recheck': r.needs_recheck, 'checks': checks, 'deterministic_pass': not any(checks.values()),
        'headings': headings, 'role_context': role_context, 'tables': tables, 'review_extracts': duties,
        'issues': r.issues, 'open_questions': r.open_questions,
        'requirement_responses': r.content_json.get('requirement_responses'), 'human_accepted': False}
    db.rollback()
out.write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
print(json.dumps({'revision': record['revision'], 'checks': checks, 'headings': headings, 'review_extract_count': len(duties)}, ensure_ascii=False))
