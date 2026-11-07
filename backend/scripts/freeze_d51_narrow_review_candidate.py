"""Freeze 1.5.50 after real positive/negative evidence-audit probe."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
out=Path('var/quality/s2-implementation-2026-10-29')
parent=skills.load_skill(root=out/'candidate-1.5.49')
assert parent['content_hash']=='16c342ee689da7a59b0340d0fda981413435b190c26ab1e1ed504185d5628a79'
target=out/'candidate-1.5.50';assert not target.exists()
shutil.copytree(parent['root'],target/'water_design_v1');root=target/'water_design_v1'
p=root/'manifest.yaml';m=yaml.safe_load(p.read_text('utf-8'))
m.update(version='1.5.50',description='Candidate: site-evidence audit without rejecting future engineering tasks',
    description_notes='D51 real probe: detect unsupported water/terrain/stratigraphic assertions, preserve future work and conditional plans. Historical numeric adoption remains under existing dedicated checks. Model findings are never fact approvals. Not adopted.')
p.write_text(yaml.safe_dump(m,allow_unicode=True,sort_keys=False),'utf-8')
with (root/'generation_brief.md').open('a',encoding='utf-8') as f:
    f.write('\n方法方案的工作动作默认是未来安排，无需每句重复拟或将。“取得数据后分析”“查明地下水类型”“遇遮挡时调整点位”是正常任务与条件，不是已调查结论。现场事实复核只判断无据的具体已知现状；历史数量采用、服务范围及合同义务由各自规则处理，不能据此否定已授权测试输入。\n')
s=skills.load_skill(root=target)
record={'version':s['version'],'root':str(target.resolve()),'content_hash':s['content_hash'],
    'parent_hash':parent['content_hash'],'files':s['files'],'adopted':False,'business_accepted':False}
(out/'candidate-1.5.50.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
print(s['version'],s['content_hash'])
