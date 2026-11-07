"""Freeze 1.5.43 after independent 1.5.42 professional review; no activation."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
out=Path('var/quality/s2-implementation-2026-10-29')
parent=skills.load_skill(root=out/'candidate-1.5.42')
meta=json.loads((out/'candidate-1.5.42.json').read_text('utf-8'))
assert parent['content_hash']==meta['content_hash']
target=out/'candidate-1.5.43'; assert not target.exists()
shutil.copytree(parent['root'],target/'water_design_v1'); root=target/'water_design_v1'
p=root/'manifest.yaml'; manifest=yaml.safe_load(p.read_text('utf-8'))
manifest.update(version='1.5.43',description='Candidate: submission milestones separate from external review; difficulty analysis avoids unsupported survey grades and mixed treatment comparisons',
    description_notes='D51: source-grounded professional corrections after four independent 1.5.42 chapters. Keep upfront brief and model-only style revision; not yet adopted.')
p.write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),'utf-8')
p=root/'chapters/08-measures.md'; value=p.read_text('utf-8')
old='- 阶段与节点：按启动准备、外业勘察、内业设计、成果校审与出版、交付与配合审查划分，节点写明前置条件、责任岗位和交付物；阶段天数只有在招标期限和可落实资源支持下才写，各阶段合计不超过服务期限。'
new='- 阶段与节点：合同期限约束成果提交时，内部节点依次为启动准备、外业勘察、内业设计、成果校审与出版、成果提交；只有这些我方可控任务按提交期限统筹。外部审查意见返回后的修改回复另列触发任务，不把外部审查、行政审批完成列成提交期限内必须完成的节点。每个节点写明前置条件、责任岗位和交付物，具体阶段天数还须有可落实资源支撑。'
assert value.count(old)==1; value=value.replace(old,new)
value=value.replace('- 监控与纠偏：周检查、月报、里程碑核对；','- 监控与纠偏：按服务期限选择周检查和成果节点核对，周期较长且合同需要时安排月报；')
p.write_text(value,'utf-8')
with (root/'chapters/05-difficulty.md').open('a',encoding='utf-8') as f:
    f.write('''

## 专业分析的控制要求（1.5.43候选）

- 三个专业节围绕关键控制目标、难点的不确定来源、影响和需核实输入展开；每节要有重点与难点的实质分析，不能只写一份勘测设计操作规程。方法用于说明如何应对，不在本章展开方案章的候选结构清单和全套计算步骤。
- 控制测量等级、测图比例尺、勘探孔深与间距须有本项目明确依据及适用条件。没有依据时写根据用途、任务精度、地形与规范要求确定的方法，不自行指定“四等及以下”或其他固定等级。
- 地基处理比较同一评价目的的候选处理工法。换填、搅拌等地基处理与护脚防冲承担不同功能，不能作为同组互相替代的方案。重点难点章写需解决的基础稳定、渗流、防冲问题及验证任务，不为凑比选列举工法。
- 现场踏勘与已有调查成果须有真实来源；拟开展识别直接写“启动阶段组织踏勘、形成清单”，不能假称已有踏勘认识。正文直接写风险与控制路径，不写“没有资料所以不预设”的免责段落。
''')
with (root/'generation_brief.md').open('a',encoding='utf-8') as f:
    f.write('\n识别依据中，把拟开展的现场踏勘写成工作步骤，不能列作已经取得的认识。没有项目依据不得承诺固定测量等级。进度表的提交节点以成果提交为止，外部审查返回后的回复另写触发与组织办法。岗位组织表每个上级岗位必须是表内一个确切岗位，不用斜杠合并多个岗位；协同关系写在职责栏。\n')
s=skills.load_skill(root=target)
record={'version':s['version'],'root':str(target.resolve()),'content_hash':s['content_hash'],
    'parent_hash':parent['content_hash'],'files':s['files'],'adopted':False,'business_accepted':False}
(out/'candidate-1.5.43.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
print(s['version'],s['content_hash'])
