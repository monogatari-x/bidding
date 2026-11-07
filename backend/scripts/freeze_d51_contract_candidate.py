"""Freeze 1.5.46: separate internal sign-off from employer change approval."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
out=Path('var/quality/s2-implementation-2026-10-29'); parent=skills.load_skill(root=out/'candidate-1.5.45')
assert parent['content_hash']=='991523d12afe42424fa72a74834ace7419d792e7554cba4cb2d731dd3c22d5c4'
target=out/'candidate-1.5.46'; assert not target.exists()
shutil.copytree(parent['root'],target/'water_design_v1'); root=target/'water_design_v1'
p=root/'manifest.yaml'; manifest=yaml.safe_load(p.read_text('utf-8'))
manifest.update(version='1.5.46',description='Candidate: employer change approval kept distinct from internal design sign-off',
    description_notes='D51 professional review: 1.5.45 follow-up draft assigned ordinary-change approval to internal roles without contract authority. Correct the role boundary upfront and review known leaking phrases. Also require enumeration counts and software/instrument terminology to match content. Not adopted.')
manifest['generation_review_phrases']+=['一般变更由设计负责人审批','重要变更由项目负责人审批',
    '招标文件载明的实质性要求为准','不在本章重复']
p.write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),'utf-8')
with (root/'chapters/10-followup.md').open('a',encoding='utf-8') as f:
    f.write('\n## 内部签审与对外变更批准\n\n项目负责人、设计负责人负责本单位内部技术复核、校审和签发，不因此获得替发包人批准设计变更或改变合同条件的权限。变更文件经内部校审后提交合同约定的有权方确认，按合同批准程序实施；只有明确合同授权时才写相应分级批准权限。图纸文字更正与改变设计条件的变更分别处理，不能自行设定“一般变更由设计负责人批准、重要变更由项目负责人批准”的对外权限。\n')
with (root/'generation_brief.md').open('a',encoding='utf-8') as f:
    f.write('\n内部技术校审、文件签发与对外设计变更批准是不同权限。没有合同明确授权，项目负责人和设计负责人只负责内部校审、签发并提交发包人或合同有权方确认，不能自行批准变更实施。列举内容时，预告的类别或方面数量必须与实际条目一致，避免写“三个方面”却只有两项；不必预告数量时直接展开。仪器写检校或检定，计算软件写验证与计算结果复核，不写软件已检定。\n')
s=skills.load_skill(root=target)
record={'version':s['version'],'root':str(target.resolve()),'content_hash':s['content_hash'],
    'parent_hash':parent['content_hash'],'files':s['files'],'adopted':False,'business_accepted':False}
(out/'candidate-1.5.46.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
print(s['version'],s['content_hash'])
