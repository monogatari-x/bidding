"""Register the user-authorized first released package; never rewrite frozen56/57/58."""
from pathlib import Path
from datetime import datetime, timezone
import argparse
import hashlib
import json
import shutil
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import SkillVersion, User
from app.services import audit, skills

p = argparse.ArgumentParser()
p.add_argument('--install', action='store_true')
args = p.parse_args()
assert settings.database_url.split('?')[0].endswith('/bid_poc')
base = Path('var/quality/s2-implementation-2026-10-29')
out = base / 'r1-release'
read = lambda p: json.loads(p.read_text('utf-8-sig'))
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
manifest = read(out / 'release-manifest.json')
release = skills.load_skill(root=out / 'package')
assert release['version'] == '1.6.0' and release['status'] == 'released' and release['content_hash'] == manifest['content_hash']
old = skills.load_skill()
assert old['version'] == '1.5.56' and old['content_hash'] == manifest['base_hash']
assert skills.hash_file_index(skills.file_index({'root': old['root'] / 'versions/1.5.56'})) == old['content_hash']
assert [n for n in set(old['files']) | set(release['files']) if old['files'].get(n) != release['files'].get(n)] == ['manifest.yaml']
assert all(sha(Path('app/services') / n) == digest for n, digest in manifest['consumer_service_sha256'].items())
tests = {}
for name in ('tests-sqlite.log', 'tests-postgres.log'):
    value = (out / name).read_text('utf-8')
    assert '706 passed' in value and 'R1 1.6.0 PYTEST_EXIT 0 FROZEN_HASH_UNCHANGED True' in value
    tests[name] = sha(out / name)
build = (out / 'frontend-build.log').read_text('utf-8')
assert 'built in' in build and 'P08Skills-' in build
check = read(base / 'd53-review/network-wait-checkpoint.json')
for version, expected in check['frozen_hashes'].items():
    assert skills.load_skill(root=base / ('candidate-' + version))['content_hash'] == expected
assert not (out / 'installation-result.json').exists()
with SessionLocal() as db:
    user = db.query(User).filter_by(account='alice').one()
    active = db.query(SkillVersion).filter_by(skill_name=old['name'], status='active').all()
    assert len(active) == 1 and active[0].version == old['version'] and active[0].content_hash == old['content_hash']
    assert not db.query(SkillVersion).filter_by(skill_name=old['name'], version='1.6.0').first()
    if not args.install:
        print('PREFLIGHT_OK R1 1.6.0 released; dual706; frontend build; frozen33-58 unchanged')
        sys.exit(0)
    record = {'installed_at': datetime.now(timezone.utc).isoformat(), 'release_name': 'R1', 'version': '1.6.0',
        'status': 'released', 'content_hash': release['content_hash'], 'base_version': old['version'],
        'base_hash': old['content_hash'], 'user_release_approval': True, 'user_content_approval': False,
        'whole_project_approved': False, 'business_rules_unchanged': True, 'new_business_generation': False,
        'safety_candidates_included': False, 'business_model': 'deepseek-v4.1-flash',
        'authorization': '用户明确要求把当前版本登记为正式的第一个可用版本，不是draft；批准R1发布登记，具体投标文件仍按院内专业校审流程使用。',
        'tests': {'sqlite': 706, 'postgres': 706, 'log_sha256': tests},
        'frontend_build_sha256': sha(out / 'frontend-build.log'),
        'consumer_service_sha256': manifest['consumer_service_sha256'],
        'evidence_inherited': ['d51-review/completion-reconciliation.json', 'd52-review/completion-reconciliation.json'],
        'known_remaining_work': ['D53安全正文及导出验收', 'S2统一整稿与全本Word验收', 'S1/S3迁移', '真实内容覆盖与资源核实', '模型长请求稳定性']}
    try:
        for rel in release['files']:
            dest = old['root'] / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(release['root'] / rel, dest)
        installed = skills.load_skill()
        assert installed['content_hash'] == release['content_hash'] and installed['status'] == 'released'
        row = skills.ensure_initial_version(db, installed, user)
        row.change_summary = 'R1首个正式可用版本（用户明确批准）：1.5.56业务规则原样发布为1.6.0/released；实际R1包双库706/706和前端构建通过，安全候选57/58未并入。'
        archive = skills.snapshot_current(installed)
        assert skills.hash_file_index(skills.file_index({'root': archive})) == installed['content_hash']
        event = audit.record(db, user, 'skill.release_user_authorized', 'skill_version', row.id, record)
        db.flush()
        record.update(active_version_id=str(row.id), audit_id=str(event.id))
        db.commit()
    except Exception:
        db.rollback()
        skills.restore_snapshot(old, old['version'])
        assert skills.load_skill()['content_hash'] == old['content_hash']
        raise
(out / 'installation-result.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
print('RELEASED R1 1.6.0', release['content_hash'], 'status=released')
