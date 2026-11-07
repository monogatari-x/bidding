"""Freeze 1.5.42: upfront brief plus explicit required model revision phrases."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
out=Path('var/quality/s2-implementation-2026-10-29')
parent=skills.load_skill(root=out/'candidate-1.5.41')
assert parent['content_hash']=='4cb175a6d3e0cdb562dba98a45bb1c6f24a3ec50726f26600e48967b3a6418d8'
target=out/'candidate-1.5.42'
assert not target.exists()
shutil.copytree(parent['root'],target/'water_design_v1')
root=target/'water_design_v1'; p=root/'manifest.yaml'
manifest=yaml.safe_load(p.read_text('utf-8'))
manifest.update(version='1.5.42',description='Candidate: upfront brief plus mandatory model revision for internal writing-process phrases',
    description_notes='D51: 1.5.41 independent outputs still contained self-defensive sentences. Configure short literal style-review phrases; input remains upfront; DeepSeek rewrites targeted blocks with claims, numbers and table shape validated; failures keep the draft and add blockers. No program deletion. Current root remains 1.5.39.',
    generation_review_phrases=['按招标文件载明','以澄清为准','本章不','本节不','不预设','不作无依据','不自行设定',
        '不编造','人员章','不纳入本章','不承诺未购买','未购买的','不新增未经','不臆断','不设无依据','。；'])
p.write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),'utf-8')
with (root/'generation_brief.md').open('a',encoding='utf-8') as f:
    f.write('\n响应节点通过受理后确认处理安排来落实。只有本合同有确切依据时，才写当日、次日或若干小时答复、到场的时限承诺。质量与进度计划按成果提交期限安排我方可控节点，外部审查意见返回后再组织修改回复，不能把外部审批完成默认纳入我方可以控制的总天数。\n')
candidate=skills.load_skill(root=target)
record={'version':candidate['version'],'root':str(target.resolve()),'content_hash':candidate['content_hash'],
        'parent_hash':parent['content_hash'],'files':candidate['files'],'adopted':False,'business_accepted':False}
(out/'candidate-1.5.42.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
print(candidate['version'],candidate['content_hash'])
