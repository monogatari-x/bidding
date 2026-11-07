"""Read-only D53 checkpoint after bounded real-generation requests timed out."""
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
from app.models import ChapterRevision, ExportJob, SkillVersion
from app.services import skills
assert settings.database_url.split('?')[0].endswith('/bid_poc')
base = Path('var/quality/s2-implementation-2026-10-29')
out = base / 'd53-review'
dest = out / 'network-wait-checkpoint.json'
assert not dest.exists()
read = lambda p: json.loads(p.read_text('utf-8-sig'))
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
skill = skills.load_skill()
expected = '7b99ab44cc04fb77d39d556d226d8992582edcaa070757a081ff6d05ded2aedb'
assert skill['version'] == '1.5.56' and skill['content_hash'] == expected
assert skills.hash_file_index(skills.file_index({'root': skill['root'] / 'versions/1.5.56'})) == expected
frozen = {}
for version in range(33, 59):
    name = f'1.5.{version}'
    frozen[name] = skills.load_skill(root=base / f'candidate-{name}')['content_hash']
    assert frozen[name] == read(base / f'candidate-{name}.json')['content_hash']
tests = {}
for version in ('1557', '1558'):
    for suffix in ('', '-pg'):
        path = out / f'package-{version}-full{suffix}.log'
        assert '706 passed' in path.read_text('utf-8') and 'PYTEST_EXIT 0 FROZEN_HASH_UNCHANGED True' in path.read_text('utf-8')
        tests[path.name] = sha(path)
errors = {}
for name in ('independent-1557-20261105T104710', 'independent-1558-20261105T105232'):
    run = out / name
    assert not (run / 'result.json').exists()
    failed = [read(p) for p in sorted(run.glob('call-*-error.json'))]
    assert len(failed) == 2 and all(p['code'] == 'LLM_NETWORK_ERROR' for p in failed)
    assert len(list(run.glob('call-*-output.json'))) == 1  # sub-outline only
    errors[name] = {'network_errors': failed, 'body_revision_created': False, 'suboutline_only': True}
request = urllib.request.Request('http://127.0.0.1:8901/api/v1/skills/water_design_v1', headers={'X-POC-User': 'alice'})
online = json.load(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10))
assert online['version'] == '1.5.56' and online['content_hash'] == expected
activation = read(base / 'd52-review/online-activation.json')
changed = [n for n, digest in activation['service_sha256'].items() if sha(Path('app/services') / n) != digest]
assert set(changed) == {'chapter_plan.py', 'section_generation.py'}
record = {'captured_at': datetime.now(timezone.utc).isoformat(), 'state': 'awaiting_gateway_for_body_validation',
    'formal_version': skill['version'], 'content_hash': expected, 'online_package_matches': True,
    'unadopted_candidates': ['1.5.57', '1.5.58'], 'frozen_hashes': frozen, 'tests': tests,
    'generation_attempts': errors, 'quota_state': 'unknown; no quota API or paid probe used',
    'd53_service_files_not_reactivated': changed, 'whole_project_approved': False,
    'required_next_action': 'Check for existing workers first; resume exact frozen58 with configured DeepSeek after gateway recovers, then inspect actual body, repair with model, review sidecars and exports before adoption.'}
with SessionLocal() as db:
    db.execute(text('SET TRANSACTION READ ONLY'))
    active = db.query(SkillVersion).filter_by(skill_name=skill['name'], status='active').all()
    assert len(active) == 1 and active[0].content_hash == expected
    assert not db.query(SkillVersion).filter(SkillVersion.skill_name == skill['name'], SkillVersion.version.in_(['1.5.57', '1.5.58']), SkillVersion.status == 'active').first()
    rejected = db.get(ChapterRevision, UUID('390047e7-edb0-4540-b388-2eb1f03d294e'))
    original = db.get(ChapterRevision, UUID('559703c7-776d-45e3-a127-15279c704b8e'))
    assert rejected.content_json == original.content_json and rejected.open_questions == original.open_questions
    assert len([i for i in rejected.issues if i['code'] == 'PROFESSIONAL_REVIEW' and i['severity'] == 'blocker' and i['status'] == 'found']) == 7
    head = db.query(ChapterRevision).filter_by(chapter_id=rejected.chapter_id).order_by(ChapterRevision.revision.desc()).first()
    assert head.id == rejected.id
    record['rejection_revision_id'] = str(rejected.id)
    for review, job_id in [('d51-review', '6de618b0-9546-4716-89ce-2212b38dcf5e'), ('d52-review', 'a2c4482b-d49e-4be6-ac9a-a3c8962a3ac8')]:
        old = read(base / review / 'completion-reconciliation.json')
        job = db.get(ExportJob, UUID(job_id))
        assert job.sha256 == old['export_sha256'] == sha(Path(job.file_path))
    record['accepted_d51_d52_exports_unchanged'] = True
    db.rollback()
dest.write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
print('CHECKPOINT_SAVED formal56; frozen33-58; dual706 each57/58; timeout attempts recorded; rejection body unchanged')
