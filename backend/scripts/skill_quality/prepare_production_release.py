"""Build a selective release from inspected production baselines. No remote writes."""
from pathlib import Path
from datetime import datetime, timezone, timedelta
import ast
import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import yaml

BASE = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BASE / 'backend'))
from app.services import skills

OUT = BASE / 'workbench/data/skill-deploy-20261111'
BEFORE = OUT / 'remote-before'
release_id = datetime.now(timezone(timedelta(hours=8))).strftime('20261111-skill161-%H%M%S')
release = OUT / release_id
payload = release / 'payload'
payload.mkdir(parents=True)
metadata = (OUT / 'remote-preflight.txt').read_text('utf-8')
baseline = json.loads(next(line[6:] for line in metadata.splitlines() if line.startswith('FILES ')))
norm = lambda data: data.replace(b'\r\n', b'\n')
sha = lambda data: hashlib.sha256(data).hexdigest()

clean = ['llm.py', 'services/skills.py', 'services/chapter_generation.py', 'services/chapter_plan.py',
         'services/chapter_repair.py', 'services/chapter_research.py', 'services/outline_plan.py',
         'services/section_generation.py', 'services/professional_repair.py', 'services/sidecar_review.py']
files = {}
for name in clean:
    rel = 'app/' + name
    old = (BEFORE / rel).read_bytes()
    # The shared workspace may receive a concurrent commit; production was inspected
    # against this exact baseline, so never move the comparison with HEAD.
    base = subprocess.check_output(['git', 'show', '2949555864a37774dc502f9995d9e2abbb9359bb:backend/' + rel], cwd=BASE)
    assert sha(old) == baseline[name] and norm(old) == norm(base), 'Production-only edits: ' + name
    files[rel] = (BASE / 'backend' / rel).read_bytes()

# This file contains pre-existing local style changes. Deploy only this task's three edits.
rel = 'app/services/blueprint.py'
text = (BEFORE / rel).read_text('utf-8')
for old, new in [
    ('from app.llm import AnthropicCompatClient, LLMError', 'from app.llm import AnthropicCompatClient, LLMError, quality_client'),
    ('skill, _err = skill_service.try_load_skill()', 'skill, _err = skill_service.try_load_skill(engineering_type=project.engineering_type)'),
    ('client = AnthropicCompatClient()', 'client = quality_client(AnthropicCompatClient)'),
]:
    assert text.count(old) == 1, 'Blueprint anchor changed'
    text = text.replace(old, new)
files[rel] = text.encode('utf-8')
for name in ('document_policy.py', 'professional_checks.py', 'proposal_quality.py'):
    rel = 'app/services/' + name
    assert baseline['services/' + name] is None, 'New service already exists on production'
    files[rel] = (BASE / 'backend' / rel).read_bytes()

# config.py already matches production byte-for-byte after newline normalization.
assert norm((BASE / 'backend/app/config.py').read_bytes()) == norm((BEFORE / 'app/config.py').read_bytes())
for rel, data in files.items():
    ast.parse(data, filename=rel)
    target = payload / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)

candidate = skills.load_skill(root=BASE / 'backend/skill_candidates/20261111-proposal-v161')
old = skills.load_skill()
assert old['version'] == '1.6.0' and old['content_hash'] == '14f97bc655ccf3ff04f16d090a7cd683d771c89c4b02a79a5b448f2767d57c6d'
dest = payload / 'skills/water_design_v1'
for rel in candidate['files']:
    target = dest / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(candidate['root'] / rel, target)
manifest = yaml.safe_load((dest / 'manifest.yaml').read_text('utf-8'))
manifest.update(status='released', release_name='河道方案生成质量修复1.6.1', release_date='2026-11-11',
                release_base_version='1.6.0', source_candidate_hash=candidate['content_hash'],
                fallback_versions={'water_supply': {'version': old['version'], 'content_hash': old['content_hash']}},
                release_notes='用户授权生产启用；河道升级，供水沿用核验归档；生成内容仍需专业校审，不自动认可已有或新投标正文。')
(dest / 'manifest.yaml').write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False, width=100), 'utf-8')
staged = skills.load_skill(root=payload / 'skills')
assert [p for p in candidate['files'] if candidate['files'][p] != staged['files'][p]] == ['manifest.yaml']

record = {'release_id': release_id, 'old_version': old['version'], 'old_skill_hash': old['content_hash'],
          'version': staged['version'], 'skill_hash': staged['content_hash'], 'source_candidate_hash': candidate['content_hash'],
          'baseline_app': {('app/' + k): v for k, v in baseline.items()},
          'app_files': {rel: sha(data) for rel, data in files.items()}, 'skill_files': staged['files'],
          'source_scope': 'Only quality workflow files; config unchanged; blueprint uses selective patch.',
          'user_deploy_authorized': True, 'business_content_approved': False, 'existing_chapters_regenerated': False,
          'local_test_result': '779 passed; complete backend suite'}
(release / 'release.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
with tarfile.open(release / 'payload.tar.gz', 'w:gz') as archive:
    archive.add(payload, arcname='payload')
    archive.add(release / 'release.json', arcname='release.json')
(OUT / 'current-release.json').write_text(json.dumps({'path': str(release), **record}, ensure_ascii=False, indent=2), 'utf-8')
print(json.dumps({'release_id': release_id, 'app_files': len(files), 'skill_hash': staged['content_hash'],
                  'source_candidate_hash': candidate['content_hash'], 'archive': str(release / 'payload.tar.gz')}, ensure_ascii=False))
