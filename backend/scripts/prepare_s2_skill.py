"""Register reviewed draft 1.5.1, asserting historical snapshots have not changed."""
from pathlib import Path
import hashlib
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User, SkillVersion
from app.services import skills

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT/'backend/var/quality/s2-implementation-2026-10-29'


def main():
    baseline = json.loads((OUT/'baseline.json').read_text('utf-8'))
    for rel, digest in baseline['files_sha256'].items():
        if '/versions/' in rel and hashlib.sha256((ROOT/rel).read_bytes()).hexdigest() != digest:
            raise RuntimeError('Historical snapshot changed: ' + rel)
    root = ROOT/'backend/skills/water_design_v1'
    source_map = json.loads((root/'river_methods_sources.json').read_text('utf-8'))
    source_map['version'] = '1.5.1'
    source_map['review_1_5_1'] = {
        'status': 'draft; code/prompt validation only, real generation still required',
        'date': '2026-10-29',
        'reference_sha256': json.loads((OUT/'reference-docx.json').read_text('utf-8'))['sha256'],
        'reference_anchors_reviewed': ['p0201-p0274', 'p0827-p1028', 'p1029-p1205', 'p1229-p1569'],
        'changes': ['Separate roughness and slope concepts', 'Separate gradually varied flow from hydraulic jumps',
                    'Select conditions for actual structure rather than universal four-case list',
                    'Add consumed stability/seepage guide', 'Respect reference conflicts and project boundaries'],
        'primary_sources': [
            {'org': 'USACE HEC', 'title': 'Applications of the Momentum Equation',
             'url': 'https://www.hec.usace.army.mil/confluence/rasdocs/ras1dtechref/6.4/theoretical-basis-for-one-dimensional-and-two-dimensional-hydrodynamic-calculations/1d-steady-flow-water-surface-profiles/applications-of-the-momentum-equation',
             'use': 'Technical distinction, independently paraphrased; not a Chinese design standard'},
            {'org': 'USACE HEC', 'title': 'Momentum Equation',
             'url': 'https://www.hec.usace.army.mil/confluence/rasdocs/ras1dtechref/6.0/theoretical-basis-for-one-dimensional-and-two-dimensional-hydrodynamic-calculations/1d-unsteady-flow-hydrodynamics/momentum-equation',
             'use': 'Friction/resistance concept check; no copied equations or figures'}]}
    if not any(c['key'] == 'stability_seepage' for c in source_map['cards']):
        source_map['cards'].append({'key': 'stability_seepage', 'title': '结构稳定与渗流复核安排',
            'source_sha256': source_map['review_1_5_1']['reference_sha256'],
            'paragraph_anchors': ['p1537-p1569'], 'source_ids': ['water-engineering-structures'],
            'review': 'Dedicated method guide; no project parameters/results; actual generation pending'})
    (root/'river_methods_sources.json').write_text(json.dumps(source_map, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    skill = skills.load_skill()
    if skill['version'] != '1.5.1':
        raise RuntimeError('Unexpected draft version')
    snapshot = root/'versions/1.5.1'
    if snapshot.exists():
        raise RuntimeError('Snapshot exists: do not overwrite')
    with SessionLocal() as db:
        if db.query(SkillVersion).filter_by(skill_name=skill['name'], version=skill['version']).first():
            raise RuntimeError('Version already registered')
        user = db.query(User).filter_by(account='alice').one()
        row = skills.ensure_initial_version(db, skill, user)
        row.change_summary = 'S2 P0-A reviewed draft: source/ordinal safety, dedicated stability guide, professional and overview corrections; real generation pending'
        skills.snapshot_current(skill)
        db.commit()
        record = {'version': row.version, 'content_hash': skill['content_hash'], 'files': skill['files'],
                  'historical_snapshots_unchanged': True, 'business_accepted': False,
                  'snapshot': str(snapshot)}
        (OUT/'skill-1.5.1.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'version': row.version, 'content_hash': skill['content_hash'], 'business_accepted': False}))


if __name__ == '__main__':
    main()
