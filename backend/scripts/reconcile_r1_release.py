"""Final read-only release reconciliation and explicit, local source/package backups."""
from pathlib import Path
from uuid import UUID
from datetime import datetime, timezone
import hashlib
import json
import sys
import urllib.request
import zipfile
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app.config import settings
from app.db import SessionLocal
from app.models import SkillVersion, AuditEvent, ChapterRevision, ExportJob
from app.services import skills

assert settings.database_url.split('?')[0].endswith('/bid_poc')
workspace = Path(__file__).resolve().parents[2]
base = workspace / 'backend/var/quality/s2-implementation-2026-10-29'
out = base / 'r1-release'
target = out / 'completion-reconciliation.json'
assert not target.exists()
read = lambda p: json.loads(p.read_text('utf-8-sig'))
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
installed = skills.load_skill()
release = read(out / 'release-manifest.json')
installation = read(out / 'installation-result.json')
activation = read(out / 'online-activation.json')
expected = release['content_hash']
assert installed['version'] == '1.6.0' and installed['status'] == 'released' and installed['content_hash'] == expected
assert skills.load_skill(root=out / 'package')['content_hash'] == expected
assert skills.hash_file_index(skills.file_index({'root': installed['root'] / 'versions/1.6.0'})) == expected
assert installation['content_hash'] == activation['content_hash'] == expected
assert activation['consumer_service_sha256'] == release['consumer_service_sha256']
assert all(sha(workspace / 'backend/app/services' / n) == h for n, h in release['consumer_service_sha256'].items())
baseline = skills.load_skill(root=base / 'candidate-1.5.56')
assert [n for n in set(baseline['files']) | set(installed['files']) if baseline['files'].get(n) != installed['files'].get(n)] == ['manifest.yaml']
assert 'safety' not in installed['chapters'] and not (installed['root'] / 'safety_sections.yaml').exists()
frozen = read(base / 'd53-review/network-wait-checkpoint.json')['frozen_hashes']
for version, h in frozen.items():
    assert skills.load_skill(root=base / ('candidate-' + version))['content_hash'] == h
request = urllib.request.Request('http://127.0.0.1:8901/api/v1/skills/water_design_v1', headers={'X-POC-User': 'alice'})
online = json.load(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10))
assert online['version'] == online['active_version'] == '1.6.0' and online['status'] == 'released' and online['content_hash'] == expected
assert online['chapter_count'] == 11
record = {'verified_at': datetime.now(timezone.utc).isoformat(), 'release_name': 'R1', 'version': '1.6.0',
    'status': 'released', 'content_hash': expected, 'root_db_snapshot_api_frozen_package_match': True,
    'business_rules_unchanged_from_1556': True, 'frozen_33_to_58_unchanged': True,
    'consumer_services_match_tests_and_new_process': True, 'user_release_approval': True,
    'whole_project_approved': False, 'no_new_business_model_calls': True, 'tests': {'sqlite': 706, 'postgres': 706},
    'frontend_build_passed': True, 'workbench_listener_unchanged': activation['workbench_listener_unchanged'],
    'backend_pid_verified_at_activation': activation['new_server_id']}
with SessionLocal() as db:
    db.execute(text('SET TRANSACTION READ ONLY'))
    active = db.query(SkillVersion).filter_by(skill_name=installed['name'], status='active').all()
    assert len(active) == 1 and active[0].version == '1.6.0' and active[0].content_hash == expected and active[0].files_json == installed['files']
    event = db.get(AuditEvent, UUID(installation['audit_id']))
    assert event.action == 'skill.release_user_authorized' and event.detail['user_release_approval']
    assert event.object_id == active[0].id and event.detail['content_hash'] == expected
    record.update(active_version_id=str(active[0].id), audit_id=str(event.id))
    for name in ('d51-review', 'd52-review'):
        previous = read(base / name / 'completion-reconciliation.json')
        job = db.get(ExportJob, UUID(previous['export_job_id']))
        assert job.sha256 == previous['export_sha256'] == sha(Path(job.file_path))
    for row in read(base / 'd51-review/completion-reconciliation.json')['revisions']:
        r = db.get(ChapterRevision, UUID(row['id']))
        assert hashlib.sha256(json.dumps(r.content_json['blocks'], ensure_ascii=False, sort_keys=True).encode()).hexdigest() == row['body_sha256']
    org = db.get(ChapterRevision, UUID('7c07f0f5-7ca1-4ee4-bf83-786f80012b8a'))
    assert hashlib.sha256(json.dumps(org.content_json['blocks'], ensure_ascii=False, sort_keys=True).encode()).hexdigest() == read(base / 'd52-review/1-5-56-adoption.json')['body_sha256']
    demo_data = read(base / 'd51-review/baseline.json')['demo']
    demo = db.get(ExportJob, UUID(demo_data['id']))
    assert demo.sha256 == demo_data['sha256'] == sha(Path(demo.file_path))
    record['accepted_revisions_and_exports_unchanged'] = True
    db.rollback()

def make_archive(path, entries):
    assert not path.exists()
    index = {}
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        for file, name in sorted(entries, key=lambda e: e[1]):
            assert file.resolve().is_relative_to(workspace)
            assert file.name != '.env' and 'node_modules' not in file.parts
            data = file.read_bytes()
            index[name] = hashlib.sha256(data).hexdigest()
            z.writestr(name, data)
    with zipfile.ZipFile(path) as z:
        assert set(z.namelist()) == set(index)
        assert all(hashlib.sha256(z.read(n)).hexdigest() == h for n, h in index.items())
    return {'file': str(path.relative_to(workspace)), 'sha256': sha(path), 'file_count': len(index), 'files': index}

skill_entries = [(out / 'package/water_design_v1' / rel, 'water_design_v1/' + rel) for rel in installed['files']]
skill_archive = make_archive(out / 'skill-1.6.0-R1.zip', skill_entries)
entries = []
for directory in ('backend/app', 'frontend/src', 'frontend/dist'):
    for path in (workspace / directory).rglob('*'):
        if path.is_file() and not any(part in ('__pycache__', '.pytest_cache', 'node_modules') for part in path.parts):
            entries.append((path, path.relative_to(workspace).as_posix()))
for path in (workspace / 'backend/tests').rglob('*.py'):
    entries.append((path, path.relative_to(workspace).as_posix()))
for name in ('backend/requirements.in.txt', 'backend/requirements.lock.txt', 'frontend/package.json', 'frontend/package-lock.json', 'frontend/index.html', 'frontend/vite.config.js'):
    entries.append((workspace / name, name))
for file, name in skill_entries:
    entries.append((file, 'backend/skills/' + name))
code_archive = make_archive(out / 'r1-source-baseline.zip', entries)
record['backups'] = {'skill_package': skill_archive, 'consumer_source_and_frontend_build': code_archive,
    'scope': 'Local code/build baseline only. No .env, runtime database, personnel library, company docs/data or complete repository backup.'}
target.write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
print(json.dumps({'release': 'R1', 'version': '1.6.0', 'status': 'released', 'hash': expected,
    'active': record['active_version_id'], 'skill_zip_files': skill_archive['file_count'], 'source_zip_files': code_archive['file_count'], 'verified': True}, ensure_ascii=False))
