"""Freeze 1.6.3 and the two output-validation fixes against inspected production."""
from pathlib import Path
from datetime import datetime
import ast, hashlib, json, shutil, sys, tarfile
import yaml

BASE=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(BASE/'backend'))
from app.services import skills
OUT=BASE/'workbench/data/skill-basis-20261112'
previous=json.loads((BASE/'workbench/data/generation-jobs-20261111/production-activation-result.json').read_text('utf-8'))
release_id='20261112-skill163-'+datetime.now().strftime('%H%M%S')
release=OUT/release_id;payload=release/'payload';payload.mkdir(parents=True)
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
baseline={'app/services/chapter_generation.py':previous['app_files']['app/services/chapter_generation.py'],
          'app/services/method_assets.py':'4cac36f160cce8fce4df8909fce0e13b9f49bd1337621071309a6ed9238463f7'}
files={}
for rel in baseline:
    source=BASE/'backend'/rel;ast.parse(source.read_bytes());target=payload/rel;target.parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(source,target);files[rel]=sha(target)
# This loader is used only by the isolated staging probe; it is not deployed.
loader=payload/'app/services/skills.py';shutil.copy2(BASE/'backend/app/services/skills.py',loader)
candidate=skills.load_skill(root=BASE/'backend/skill_candidates/20261112-basis-goals-v163')
dest=payload/'skills/water_design_v1'
for rel in candidate['files']:
    target=dest/rel;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(candidate['root']/rel,target)
manifest=yaml.safe_load((dest/'manifest.yaml').read_text('utf-8'))
manifest.update(status='released',release_name='勘察设计依据与目标指引补齐1.6.3',release_date='2026-11-12',
                source_candidate_hash=candidate['content_hash'],release_notes='补齐色达项目现有目录；保留严格专业指引校验。')
(dest/'manifest.yaml').write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False,width=100),'utf-8')
staged=skills.load_skill(root=payload/'skills')
bindings={'项目总体方案':'overall','质量安全保障方案':'quality_safety','进度保障方案':'schedule',
          '团队人员配置':'personnel','履约能力':'capability','服务内容':'service_scope','成果要求':'deliverables',
          '安全责任要求':'safety','勘察设计依据、勘察设计工作目标':'basis_goals'}
record={'release_id':release_id,'old_version':'1.6.2','old_skill_hash':'b5f4a8c61be3c73981c6cb8cb2d62052d6b8c7ddbe3427020c326cb4d802405b',
        'version':'1.6.3','skill_hash':staged['content_hash'],'source_candidate_hash':candidate['content_hash'],
        'legacy_skill_hash':'14f97bc655ccf3ff04f16d090a7cd683d771c89c4b02a79a5b448f2767d57c6d',
        'baseline_app':baseline,'app_files':files,'skill_files':staged['files'],'loader_hash':sha(loader),
        'expected_bindings':bindings,'expected_live_projects':{'81e06bd6-9fb5-49ec-b06e-c7d6e85719d7':18,'4fbc4427-dbe5-498b-b431-235020fda15a':10},
        'expected_project_chapters':18,'expected_project_forms':10,'require_generation_jobs_idle':True,
        'change_summary':'补齐设计依据及工作目标独立指引，色达10章与火石沟18章完整预检；图示结构在模型输出阶段校验。',
        'user_deploy_authorized':True,'business_content_approved':False,'existing_chapters_regenerated':False}
op=BASE/'backend/scripts/skill_quality/activate_production_release.py';ast.parse(op.read_bytes());shutil.copy2(op,release/'activate.py')
record['operator_sha256']=sha(op)
(release/'release.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
with tarfile.open(release/'payload.tar.gz','w:gz') as t:
    for rel in ['payload','release.json','activate.py']:t.add(release/rel,arcname=rel)
(OUT/'current-release.json').write_text(json.dumps({'path':str(release),**record},ensure_ascii=False,indent=2),'utf-8')
print(json.dumps({'release_id':release_id,'version':staged['version'],'hash':staged['content_hash'],'candidate_hash':candidate['content_hash']},ensure_ascii=False))
