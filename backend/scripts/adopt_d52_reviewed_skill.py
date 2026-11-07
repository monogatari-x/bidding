"""One-time adoption of the exact D52 package after body, tests and final export review."""
from pathlib import Path
from uuid import UUID
from datetime import datetime, timezone
import hashlib
import json
import shutil
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import SkillVersion, ChapterRevision, ExportJob, User
from app.services import audit, skills

assert settings.database_url.split('?')[0].endswith('/bid_poc')
base = Path('var/quality/s2-implementation-2026-10-29'); out = base / 'd52-review'
assert not (out / '1-5-56-adoption.json').exists()
read = lambda p: json.loads(p.read_text('utf-8'))
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
evidence = out / 'export-1556-corrected'
visual = read(evidence / 'visual-review.json')
assert visual['target_pages_complete'] and not visual['whole_book_visual_review']
assert not visual['blocking_layout_findings'] and not visual['unresolved_source_semantic_findings']
tests = {}
for name in ('package-1556-final-full.log', 'package-1556-final-full-pg.log'):
    value = (out / name).read_text('utf-8')
    assert '696 passed' in value and 'PYTEST_EXIT 0 FROZEN_HASH_UNCHANGED True' in value
    tests[name] = sha(out / name)
candidate = skills.load_skill(root=base / 'candidate-1.5.56')
assert candidate['content_hash'] == '7b99ab44cc04fb77d39d556d226d8992582edcaa070757a081ff6d05ded2aedb'
old = skills.load_skill()
assert old['version'] == '1.5.52' and old['content_hash'] == 'b7ffb067eefe9836789a374ba902009e7b6bf3bf349cc41155b5bc6ead6cb013'
assert old['root'].resolve() == Path(__file__).resolve().parents[1] / 'skills/water_design_v1'
snapshot = old['root'] / 'versions/1.5.52'
assert skills.hash_file_index(skills.file_index({'root': snapshot})) == old['content_hash']
inspection = read(out / 'professionally-repaired-20261105T101240/inspection-after-claims.json')
assert inspection['revision_id'] == '7c07f0f5-7ca1-4ee4-bf83-786f80012b8a' and inspection['deterministic_pass']
job_data = read(evidence / 'export-job.json')
assert visual['export_job_id'] == job_data['id'] and visual['docx_sha256'] == job_data['sha256'] == sha(evidence / 'product-export.docx')
record = {'version': '1.5.56', 'content_hash': candidate['content_hash'], 'from_version': '1.5.52',
    'adopted_at': datetime.now(timezone.utc).isoformat(), 'reviewer': 'GPT', 'business_model': 'deepseek-v4.1-flash',
    'reviewed_revision_id': inspection['revision_id'], 'body_sha256': inspection['body_sha256'],
    'user_approval': False, 'whole_project_approved': False, 'historical_replay_only': True,
    'basis': '用户授权继续按总方案开发并复核原稿、优化和验收Skill；不是用户逐字批准本轮新稿。',
    'independent_generation_revision': '4758f93e-32bf-4172-8da6-1721e62bf54c',
    'professional_repair_revision': '3a525b54-c547-46aa-8a57-38513e8ccec9',
    'metadata_review_revision': 'ad99df58-4014-4dd0-a7a9-a40e57d8c0cc',
    'claim_semantic_review_revision': inspection['revision_id'],
    'export_job_id': job_data['id'], 'export_sha256': job_data['sha256'], 'visual_review': visual,
    'tests': {'sqlite': 696, 'postgres': 696, 'log_sha256': tests}, 'frozen_metadata_unchanged': True,
    'online_updated': False, 'service_sha256': {p.name: sha(p) for p in sorted(Path('app/services').glob('*.py'))},
    'known_limits': ['整本与S1/S3尚未验收', '当前投入、资格/社保附件及独立校审具体人选仍待业务核实',
        '目录页码须Word更新；审阅稿不是正式投标文件', '问题清单仍保留重复语义问题，未冒充均已关闭',
        '独立首稿仍需人工专业审读，真实定修和引用修正均留证，不宣称无需复核自动可投标']}
with SessionLocal() as db:
    user = db.query(User).filter_by(account='alice').one()
    active = db.query(SkillVersion).filter_by(skill_name=old['name'], status='active').all()
    assert len(active) == 1 and active[0].version == old['version'] and active[0].content_hash == old['content_hash']
    assert not db.query(SkillVersion).filter_by(skill_name=old['name'], version='1.5.56').first()
    revision = db.get(ChapterRevision, UUID(inspection['revision_id']))
    body_hash = hashlib.sha256(json.dumps(revision.content_json['blocks'], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    assert body_hash == inspection['body_sha256']
    job = db.get(ExportJob, UUID(job_data['id']))
    assert job.sha256 == job_data['sha256'] == sha(Path(job.file_path))
    assert any(c['revision_id'] == str(revision.id) for c in job.coverage_manifest['generated_chapters'])
    try:
        for rel in candidate['files']:
            dest = old['root'] / rel; dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(candidate['root'] / rel, dest)
        installed = skills.load_skill()
        assert installed['content_hash'] == candidate['content_hash']
        row = skills.ensure_initial_version(db, installed, user)
        row.change_summary = 'D52机构职责章原稿对齐：完整专业职责与输入校审流程、已采用岗位投影、正向前置文风、合同权限/现场职责分界；独立生成和专业定修后验收，当前人员证明及整本未批准。'
        archive = skills.snapshot_current(installed)
        assert skills.hash_file_index(skills.file_index({'root': archive})) == installed['content_hash']
        audit.record(db, user, 'skill.adopt_after_independent_review', 'skill_version', row.id, record)
        db.commit()
    except Exception:
        db.rollback(); skills.restore_snapshot(old, old['version'])
        assert skills.load_skill()['content_hash'] == old['content_hash']
        raise
(out / '1-5-56-adoption.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
print('ADOPTED', record['version'], record['content_hash'], 'whole_project_approved=False')
