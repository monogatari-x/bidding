"""Freeze reviewed response code, Skill 1.6.4 and the matching frontend."""
from pathlib import Path
from datetime import datetime
import ast
import hashlib
import json
import shutil
import sys
import tarfile
import yaml
import argparse

parser=argparse.ArgumentParser();parser.add_argument('--version',choices=('1.6.4','1.6.5'),default='1.6.4');parser.add_argument('--code-only',action='store_true');args=parser.parse_args()
version=args.version;code_version=version.replace('.','')

BASE = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BASE/'backend'))
from app.services import skills

OUT = BASE/'workbench/data/response-20261112'
before = OUT/('before-controls' if args.code_only else 'before-165' if version=='1.6.5' else 'before')
baseline = json.loads((before/'baseline.json').read_text('utf-8'))
assert baseline['runtime']['skill_version'] == (version if args.code_only else '1.6.4' if version=='1.6.5' else '1.6.3')
assert not baseline['runtime']['active_jobs']
release_id = '20261112-response'+code_version+('-controls' if args.code_only else '')+'-'+datetime.now().strftime('%H%M%S')
stage = OUT/release_id
payload = stage/'payload'; payload.mkdir(parents=True)
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
files = {}
app_baseline = dict(baseline['files'])
new_files = ['app/services/proposal_requirements.py', 'app/services/proposed_schedule.py',
             'app/services/standards_gateway.py', 'app/services/standards_lookup.py']
for rel in dict.fromkeys([*app_baseline, *new_files]):
    target = payload/rel; target.parent.mkdir(parents=True, exist_ok=True)
    text = (BASE/'backend'/rel).read_text('utf-8')
    if rel == 'app/services/blueprint.py':
        # Other local blueprint edits are not part of this release. Apply just
        # our reviewed plan-vs-fact instruction to the inspected production base.
        text = (before/rel).read_text('utf-8')
        old = '        "5. 任何字符串都不要出现输入中没有的数字。没有依据的数值直接不写；"'
        new = ('        "5. 采购事实、工程参数和企业资料中的数字不得编造；拟实施进度属于投标方案，"\n'
               '        "有合同总周期时应规划阶段相对日、前置条件、提资和校审节点，明确为拟定计划而非采购指定日期。"\n'
               '        "不得因采购未指定每阶段天数就只安排原则说明。未核验的工程或企业数值直接不写；"')
        if old in text:
            assert text.count(old) == 1
            text = text.replace(old, new)
        else:
            assert new in text, 'Inspected blueprint prompt differs; review before release'
    ast.parse(text, filename=rel); target.write_text(text, 'utf-8', newline='\n')
    files[rel] = sha(target)
    app_baseline.setdefault(rel, None)
candidate = skills.load_skill(root=BASE/('backend/skill_candidates/20261112-response-v'+code_version))
destination = payload/'skills/water_design_v1'
for rel in candidate['files']:
    target = destination/rel; target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(candidate['root']/rel, target)
manifest = yaml.safe_load((destination/'manifest.yaml').read_text('utf-8'))
manifest.update(status='released', release_name='采购响应与成稿质量修复'+version, release_date='2026-11-12',
                source_candidate_hash=candidate['content_hash'],
                release_notes='章节要求统一路由、合同硬检查、拟定计划与资源缺项；院内规范原文候选接入。')
(destination/'manifest.yaml').write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False, width=100), 'utf-8')
released = skills.load_skill(root=payload/'skills')
if args.code_only:assert released['content_hash']==baseline['runtime']['skill_hash'],'Code-only release changed Skill content'
shutil.copytree(BASE/'frontend/dist', payload/'frontend/dist')
front = {} if args.code_only else {p.relative_to(payload/'frontend/dist').as_posix(): sha(p) for p in (payload/'frontend/dist').rglob('*') if p.is_file()}
operator = BASE/'backend/scripts/skill_quality/activate_production_release.py'
ast.parse(operator.read_bytes()); shutil.copy2(operator, stage/'activate.py')
bindings = {'项目总体方案':'overall','质量安全保障方案':'quality_safety','进度保障方案':'schedule',
            '团队人员配置':'personnel','履约能力':'capability','服务内容':'service_scope',
            '成果要求':'deliverables','勘察设计依据、勘察设计工作目标':'basis_goals'}
record = {'release_id':release_id,'version':version,'old_version':baseline['runtime']['skill_version'],
          'old_skill_hash':baseline['runtime']['skill_hash'],'skill_hash':released['content_hash'],
          'source_candidate_hash':candidate['content_hash'],
          'legacy_skill_hash':'14f97bc655ccf3ff04f16d090a7cd683d771c89c4b02a79a5b448f2767d57c6d',
          'baseline_app':app_baseline,'app_files':files,'skill_files':released['files'],
          'code_only':args.code_only,
          'loader_hash':files['app/services/skills.py'],'operator_sha256':sha(operator),
          'expected_bindings':bindings,'expected_live_projects':{},
          'expected_project_chapters':18,'expected_project_forms':13,
          'require_generation_jobs_idle':True,'response_verification':True,
          'frontend_files':front,'served_index_before':baseline['served_index_sha256'],
          'change_summary':'修复要求分配、合同响应、拟定进度和证据修复；缺真实资源保留待补清单；规范库接入保持候选状态。',
          'user_deploy_authorized':True,'business_content_approved':False,'existing_chapters_regenerated':False,
          'glm_scope_unchanged':['chapter_research.py','research_tools.py','ops/research_allowlist.txt','.env','container mounts']}
(stage/'release.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
with tarfile.open(stage/'payload.tar.gz','w:gz') as archive:
    for name in ('payload','release.json','activate.py'): archive.add(stage/name, arcname=name)
(OUT/'current-release.json').write_text(json.dumps({'path':str(stage),**record}, ensure_ascii=False, indent=2), 'utf-8')
print(json.dumps({'release_id':release_id,'hash':released['content_hash'],'app_files':len(files),'frontend_files':len(front)},ensure_ascii=False))
