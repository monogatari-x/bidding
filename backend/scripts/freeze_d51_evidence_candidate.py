"""Freeze 1.5.49: enable evidence audit alongside upfront professional rules."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
out=Path('var/quality/s2-implementation-2026-10-29')
parent=skills.load_skill(root=out/'candidate-1.5.48')
assert parent['content_hash']=='0f9c24707b104557dcf8b5bf618440aecee31b5970ada26321350db8eea1615f'
target=out/'candidate-1.5.49';assert not target.exists()
shutil.copytree(parent['root'],target/'water_design_v1');root=target/'water_design_v1'
p=root/'manifest.yaml';m=yaml.safe_load(p.read_text('utf-8'))
m.update(version='1.5.49',generation_evidence_review=True,
    description='Candidate: upfront writing rules with nonnumeric project-evidence audit',
    description_notes='D51: independent 1.5.48 still asserted unsupported site conditions. Enable a separate configured-model evidence review, targeted model correction, and re-review. Failed review keeps draft and explicit blocker. No automatic fact approval. Not adopted.')
p.write_text(yaml.safe_dump(m,allow_unicode=True,sort_keys=False),'utf-8')
with (root/'generation_brief.md').open('a',encoding='utf-8') as f:
    f.write('\n输出前逐段核对涉及本工程现状的陈述是否在输入来源中真实出现。区域一般特征不能自动证明某段水深、流速、岸坡或地层组合。将未证实事项落实为调查、测量、测试与参数复核任务，不写免责声明。系统另行复核非数值事实和技术逻辑，发现问题交模型修订并复核，审阅结果不代表事实批准。\n')
s=skills.load_skill(root=target)
record={'version':s['version'],'root':str(target.resolve()),'content_hash':s['content_hash'],
    'parent_hash':parent['content_hash'],'files':s['files'],'adopted':False,'business_accepted':False}
(out/'candidate-1.5.49.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
print(s['version'],s['content_hash'])
