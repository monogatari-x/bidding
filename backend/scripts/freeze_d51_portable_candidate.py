"""Freeze 1.5.47: remove sample-specific deadline from the reusable writing example."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
out=Path('var/quality/s2-implementation-2026-10-29'); parent=skills.load_skill(root=out/'candidate-1.5.46')
assert parent['content_hash']=='c9cd5b3fcc1df401046ed156358ec02cf347ef4c7a00bb0941b8cf95fd55a587'
target=out/'candidate-1.5.47'; assert not target.exists()
shutil.copytree(parent['root'],target/'water_design_v1'); root=target/'water_design_v1'
p=root/'manifest.yaml'; manifest=yaml.safe_load(p.read_text('utf-8'))
manifest.update(version='1.5.47',description='Candidate: reusable writing brief without a sample-specific deadline',
    description_notes='D51 portability review: remove the illustrative 30-day deadline from generation_brief. Actual deadlines still come solely from the current project facts. Eleven cards and review mechanisms unchanged. Not adopted.')
p.write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),'utf-8')
p=root/'generation_brief.md'; value=p.read_text('utf-8')
old='1. 直接陈述工程事实、工作安排与服务动作。例：“勘察设计文件编制与提交期限为30日。”不要写成“本工程购买的是……”“按招标文件载明为……”。示例数字只说明句式，实际期限必须从本项目有效事实取值。'
new='1. 直接陈述工程事实、工作安排与服务动作。写明本项目有效事实给出的成果提交期限及相应工作安排，不额外介绍取数过程；不要写成“本工程购买的是……”“按招标文件载明为……”。实际期限只能来自本项目有效事实，不能套用其他项目的期限。'
assert value.count(old)==1; p.write_text(value.replace(old,new),'utf-8')
assert '30日' not in p.read_text('utf-8')
s=skills.load_skill(root=target)
record={'version':s['version'],'root':str(target.resolve()),'content_hash':s['content_hash'],
    'parent_hash':parent['content_hash'],'files':s['files'],'adopted':False,'business_accepted':False}
(out/'candidate-1.5.47.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
print(s['version'],s['content_hash'])
