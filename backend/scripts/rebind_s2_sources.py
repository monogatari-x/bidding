"""Plan/apply exact S2 source repair. Baseline required; old document permissions never change."""
from pathlib import Path
from uuid import UUID
import argparse
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User
from app.services.source_rebinding import rebind_sources, validate_mapping
from app.models import Project

OUT = Path('var/quality/s2-implementation-2026-10-29')
PID = UUID('8e4b86dc-af19-460d-af71-a2fa41c3d371')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    baseline = json.loads((OUT/'baseline.json').read_text('utf-8'))
    docs = {d['id']: d for d in baseline['documents']}
    versions = {v['id']: v for v in baseline['versions']}
    mapping = {}
    for block in baseline['blocks']:
        v = versions[block['document_version_id']]
        d = docs[v['document_id']]
        if d['lifecycle_status'] != 'deleted':
            continue
        matches = []
        for target in baseline['blocks']:
            tv = versions[target['document_version_id']]
            td = docs[tv['document_id']]
            if (td['lifecycle_status'] == 'active' and td['classification'] in ('public', 'redacted_allowed')
                and tv['sha256'] == v['sha256'] and d['role'] == td['role']
                and target['text'] == block['text'] and target['content_sha256'] == block['content_sha256']
                and target['page_no'] == block['page_no'] and target['block_type'] == block['block_type']):
                matches.append(target['id'])
        if len(matches) == 1:
            mapping[block['id']] = matches[0]
        elif len(matches) > 1:
            raise RuntimeError('Ambiguous replacement; manual mapping required')
    with SessionLocal() as db:
        project = db.get(Project, PID)
        validate_mapping(db, project, mapping)
        if args.apply:
            if (OUT/'source-rebinding.json').exists():
                # Re-running is safe: service returns no new revisions if already applied.
                destination = OUT/'source-rebinding-repeat.json'
            else:
                destination = OUT/'source-rebinding.json'
            user = db.query(User).filter_by(account='alice').one()
            result = rebind_sources(db, user, PID, mapping)
            destination.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
            db.commit()
            print(json.dumps({'mapped_blocks': len(mapping), 'new_fact_revisions': len(result['new_revisions']['facts']),
                              'new_requirement_revisions': len(result['new_revisions']['requirements']),
                              'changed_chapters': len(result['changed_chapters']), 'result': str(destination)}))
        else:
            (OUT/'source-rebinding-plan.json').write_text(json.dumps(mapping, indent=2), encoding='utf-8')
            print(json.dumps({'mapped_blocks': len(mapping), 'applied': False}))


if __name__ == '__main__':
    main()
