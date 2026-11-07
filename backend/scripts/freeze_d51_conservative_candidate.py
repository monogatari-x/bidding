"""Freeze 1.5.51: keep verified guidance, quarantine unreliable semantic auto-repair."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
out=Path('var/quality/s2-implementation-2026-10-29')
parent=skills.load_skill(root=out/'candidate-1.5.50')
assert parent['content_hash']=='55c5c8f2a00ebeaced3d296c1ea8caf167d8b26f5c40cdf1e3614b626478a5b4'
target=out/'candidate-1.5.51';assert not target.exists()
shutil.copytree(parent['root'],target/'water_design_v1');root=target/'water_design_v1'
p=root/'manifest.yaml';m=yaml.safe_load(p.read_text('utf-8'))
m.update(version='1.5.51',generation_evidence_review=False,
    description='Candidate: upfront professional guidance and deterministic-guided model repair with independent professional acceptance',
    description_notes='D51: keep successful upfront rules and exact checks; disable experimental semantic automatic rewriting after real false positives on legitimate plans and historical inputs. Professional acceptance remains required. Frozen experimental runs retained. Not adopted.')
p.write_text(yaml.safe_dump(m,allow_unicode=True,sort_keys=False),'utf-8')
p=root/'generation_brief.md';value=p.read_text('utf-8')
old='系统另行复核非数值事实和技术逻辑，发现问题交模型修订并复核，审阅结果不代表事实批准。'
assert value.count(old)==1
value=value.replace(old,'正文仍须经过独立专业审读；数值与引用检查通过不能替代现场事实和技术逻辑核对。')
p.write_text(value,'utf-8')
s=skills.load_skill(root=target)
record={'version':s['version'],'root':str(target.resolve()),'content_hash':s['content_hash'],
    'parent_hash':parent['content_hash'],'files':s['files'],'adopted':False,'business_accepted':False}
(out/'candidate-1.5.51.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
print(s['version'],s['content_hash'])
