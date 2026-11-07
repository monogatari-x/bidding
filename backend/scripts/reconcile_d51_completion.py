"""Read-only final reconciliation; never overwrite D51's initial baseline."""
from pathlib import Path
from uuid import UUID
from datetime import datetime, timezone
import hashlib
import json
import sys
import urllib.request
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app.config import settings
from app.db import SessionLocal
from app.models import AuditEvent, ChapterRevision, ExportJob, SkillVersion
from app.services import skills

base = Path('var/quality/s2-implementation-2026-10-29')
out = base / 'd51-review'
target = out / 'completion-reconciliation.json'
assert not target.exists()
assert settings.database_url.split('?')[0].endswith('/bid_poc')
read = lambda p: json.loads(p.read_text('utf-8-sig'))
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
body_hash = lambda b: hashlib.sha256(json.dumps(b, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
initial = read(out / 'baseline.json')
installed = skills.load_skill()
expected = 'b7ffb067eefe9836789a374ba902009e7b6bf3bf349cc41155b5bc6ead6cb013'
assert installed['version'] == '1.5.52' and installed['content_hash'] == expected
assert skills.load_skill(root=base / 'candidate-1.5.52')['content_hash'] == expected
archive = installed['root'] / 'versions/1.5.52'
assert skills.hash_file_index(skills.file_index({'root': archive})) == expected
frozen = {}
for version, old in initial['candidates'].items():
    candidate = skills.load_skill(root=base / ('candidate-' + version))
    meta = read(base / ('candidate-' + version + '.json'))
    assert candidate['content_hash'] == old['hash'] == meta['content_hash']
    frozen[version] = candidate['content_hash']
activation = read(out / 'online-activation.json')
assert activation['content_hash'] == expected and activation['workbench_listener_unchanged']
assert all(sha(Path('app/services') / name) == digest for name, digest in activation['service_sha256'].items())
request = urllib.request.Request('http://127.0.0.1:8901/api/v1/skills/water_design_v1', headers={'X-POC-User': 'alice'})
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
online = json.load(opener.open(request, timeout=10))
assert online['version'] == '1.5.52' and online['content_hash'] == expected
decisions = read(out / 'professionally-repaired-20261105T000450/independent-review-final/prepared-decisions.json')
job_data = read(out / 'export-1552-final/export-job.json')
visual = read(out / 'export-1552-final/visual-review.json')
assert visual['export_job_id'] == job_data['id'] and visual['docx_sha256'] == job_data['sha256']
record = {'verified_at': datetime.now(timezone.utc).isoformat(), 'root_version': installed['version'],
          'content_hash': expected, 'snapshot_matches': True, 'online_version': online['version'],
          'services_unchanged_since_activation': True, 'workbench_listener_unchanged': True,
          'original_frozen_hashes': frozen, 'revisions': [], 'whole_project_approved': False}
with SessionLocal() as db:
    db.execute(text('SET TRANSACTION READ ONLY'))
    active = db.query(SkillVersion).filter_by(skill_name=installed['name'], status='active').all()
    assert len(active) == 1 and active[0].version == '1.5.52' and active[0].content_hash == expected
    record['active_version_ids'] = [str(r.id) for r in active]
    events = db.query(AuditEvent).filter_by(action='skill.adopt_after_independent_review', object_id=active[0].id).all()
    assert len(events) == 1 and events[0].detail['content_hash'] == expected
    record['adoption_audit_id'] = str(events[0].id)
    demo = db.get(ExportJob, UUID(initial['demo']['id']))
    assert demo.sha256 == initial['demo']['sha256'] == sha(Path(demo.file_path))
    record['original_demo_unchanged'] = True
    job = db.get(ExportJob, UUID(job_data['id']))
    assert job.sha256 == job_data['sha256'] == sha(Path(job.file_path))
    assert job.sha256 == sha(out / 'export-1552-final/product-export.docx')
    generated = {r['id']: r for r in job.coverage_manifest['generated_chapters']}
    for d in decisions:
        rev = db.get(ChapterRevision, UUID(d['revision_id']))
        assert body_hash(rev.content_json['blocks']) == d['body_sha256']
        assert generated[str(rev.chapter_id)]['revision_id'] == str(rev.id)
        assert not rev.needs_recheck
        record['revisions'].append({'id': str(rev.id), 'revision': rev.revision, 'body_sha256': d['body_sha256'], 'model': rev.model})
    assert generated['91d4ff88-f6c4-453e-bb19-cb604c83932a']['revision'] == 41
    original_personnel = next(r for r in demo.coverage_manifest['generated_chapters'] if r['revision_id'].startswith('556558aa'))
    assert generated[original_personnel['id']]['revision_id'] == original_personnel['revision_id']
    assert generated[original_personnel['id']]['revision'] == 9
    record['export_job_id'] = str(job.id)
    record['export_sha256'] = job.sha256
    record['visual_reviewed_pages'] = len(visual['reviewed_pages'])
    db.rollback()
target.write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
print(json.dumps({'complete': True, 'active': '1.5.52', 'online': '1.5.52', 'revisions_verified': len(record['revisions']), 'original_demo_unchanged': True}))
