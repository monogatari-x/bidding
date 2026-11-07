"""Read-only reconciliation of D52 adoption, selected revision and preserved baselines."""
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

assert settings.database_url.split('?')[0].endswith('/bid_poc')
base = Path('var/quality/s2-implementation-2026-10-29')
out = base / 'd52-review'
target = out / 'completion-reconciliation.json'
assert not target.exists()
read = lambda p: json.loads(p.read_text('utf-8-sig'))
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
body_hash = lambda x: hashlib.sha256(json.dumps(x, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
installed = skills.load_skill()
adoption = read(out / '1-5-56-adoption.json')
activation = read(out / 'online-activation.json')
expected = adoption['content_hash']
assert installed['version'] == '1.5.56' and installed['content_hash'] == expected == activation['content_hash']
assert skills.hash_file_index(skills.file_index({'root': installed['root'] / 'versions/1.5.56'})) == expected
assert all(sha(Path('app/services') / n) == h for n, h in activation['service_sha256'].items())
assert activation['service_sha256'] == adoption['service_sha256']
frozen = {}
for version in range(33, 57):
    name = f'1.5.{version}'
    meta = read(base / f'candidate-{name}.json')
    digest = skills.load_skill(root=base / f'candidate-{name}')['content_hash']
    assert digest == meta['content_hash']
    frozen[name] = digest
request = urllib.request.Request('http://127.0.0.1:8901/api/v1/skills/water_design_v1', headers={'X-POC-User': 'alice'})
online = json.load(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10))
assert online['version'] == '1.5.56' and online['content_hash'] == expected
job_data = read(out / 'export-1556-corrected/export-job.json')
record = {'verified_at': datetime.now(timezone.utc).isoformat(), 'version': '1.5.56', 'content_hash': expected,
    'root_snapshot_db_online_match': True, 'service_hashes_match_adoption_and_activation': True,
    'frozen_candidates': frozen, 'whole_project_approved': False, 'model': 'deepseek-v4.1-flash'}
with SessionLocal() as db:
    db.execute(text('SET TRANSACTION READ ONLY'))
    active = db.query(SkillVersion).filter_by(skill_name=installed['name'], status='active').all()
    assert len(active) == 1 and active[0].version == '1.5.56' and active[0].content_hash == expected
    events = db.query(AuditEvent).filter_by(action='skill.adopt_after_independent_review', object_id=active[0].id).all()
    assert len(events) == 1 and events[0].detail['reviewed_revision_id'] == adoption['reviewed_revision_id']
    record['active_version_id'] = str(active[0].id)
    record['audit_id'] = str(events[0].id)
    revision = db.get(ChapterRevision, UUID(adoption['reviewed_revision_id']))
    assert body_hash(revision.content_json['blocks']) == adoption['body_sha256'] and not revision.needs_recheck
    assert revision.model == 'deepseek-v4.1-flash'
    job = db.get(ExportJob, UUID(job_data['id']))
    assert job.sha256 == job_data['sha256'] == sha(Path(job.file_path)) == sha(out / 'export-1556-corrected/product-export.docx')
    generated = {r['id']: r for r in job.coverage_manifest['generated_chapters']}
    assert generated[str(revision.chapter_id)]['revision_id'] == str(revision.id)
    previous = db.get(ExportJob, UUID('6de618b0-9546-4716-89ce-2212b38dcf5e'))
    old_record = read(base / 'd51-review/completion-reconciliation.json')
    assert previous.sha256 == old_record['export_sha256'] == sha(Path(previous.file_path))
    for row in previous.coverage_manifest['generated_chapters']:
        if row['id'] != str(revision.chapter_id):
            assert generated[row['id']]['revision_id'] == row['revision_id']
    d51_initial = read(base / 'd51-review/baseline.json')
    demo = db.get(ExportJob, UUID(d51_initial['demo']['id']))
    assert demo.sha256 == d51_initial['demo']['sha256'] == sha(Path(demo.file_path))
    roster = read(out / 'accepted-personnel.json')
    assert db.get(ChapterRevision, UUID(roster['id'])).content_json == roster['content']
    record.update({'revision_id': str(revision.id), 'revision': revision.revision, 'body_sha256': adoption['body_sha256'],
        'export_job_id': str(job.id), 'export_sha256': job.sha256, 'd51_other_chapters_unchanged': True,
        'original_demo_and_d51_export_unchanged': True, 'accepted_personnel_content_unchanged': True})
    db.rollback()
target.write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
print('RECONCILED 1.5.56 root/snapshot/DB/API; frozen33-56; selected rev10; D51 preserved')
