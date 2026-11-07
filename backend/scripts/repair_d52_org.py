"""Bounded, explicitly recorded DeepSeek repair of the reviewed org chapter."""
from pathlib import Path
from datetime import datetime
from uuid import UUID
import argparse
import json
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import ChapterRevision, User
from app.services import chapter_generation as cg, professional_repair

p = argparse.ArgumentParser(); p.add_argument('run', type=Path); p.add_argument('findings', type=Path)
p.add_argument('--revision-id'); p.add_argument('--constraints', type=Path)
args = p.parse_args()
assert settings.database_url.split('?')[0].endswith('/bid_poc')
read = lambda p: json.loads(p.read_text('utf-8'))
save = lambda p, d: p.write_text(json.dumps(d, ensure_ascii=False, indent=2, default=str), 'utf-8')
metadata = read(args.run / 'metadata.json')
findings = read(args.findings)
constraints = read(args.constraints) if args.constraints else {}
out = args.run.parent / ('professionally-repaired-' + datetime.now().strftime('%Y%m%dT%H%M%S'))
out.mkdir(exist_ok=False)
save(out / 'metadata.json', {**metadata, 'full_regeneration': False, 'base_run': str(args.run)})
save(out / 'findings.json', findings)
rid = args.revision_id or read(args.run / 'result.json')['revision']['id']
with SessionLocal() as db:
    user = db.query(User).filter_by(account='alice').one()
    base = db.get(ChapterRevision, UUID(rid))
    original = {b['id']: b for b in base.content_json['blocks']}
    revised = professional_repair.repair(db, user, rid,
        Path('var/quality/s2-implementation-2026-10-29') / ('candidate-' + metadata['version']), findings,
        constraints.get('forbidden_by_block'), editable_table_cells=constraints.get('editable_table_cells'), checkpoint_dir=out / 'checkpoints')
    changed = revised.input_snapshot['professional_review']['changed']
    assert set(findings) <= set(changed), 'A reviewed target remained unchanged'
    assert all(b == original[b['id']] for b in revised.content_json['blocks'] if b['id'] not in findings)
    db.commit()
    save(out / 'result.json', {'revision': cg.serialize_revision(revised), 'base_run_revision_id': rid, 'full_regeneration': False})
    (out / 'final.txt').write_text('\n\n'.join(f"[{b['id']}] {cg._block_search_text(b)}" for b in revised.content_json['blocks']), 'utf-8')
    save(out / 'target-diff.json', [{'id': b['id'], 'before': original[b['id']], 'after': b, 'changed': b != original[b['id']]} for b in revised.content_json['blocks'] if b['id'] in findings])
    print('REPAIRED', revised.id, revised.revision, 'OUTPUT', out, flush=True)
