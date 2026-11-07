"""Freeze reusable professional findings as 1.5.48 before independent regeneration."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
out=Path('var/quality/s2-implementation-2026-10-29')
parent=skills.load_skill(root=out/'candidate-1.5.47')
assert parent['content_hash']=='0ae119031cbb5658ececbb0122409537e6e23a7241435a9768fbbd6fb571c472'
target=out/'candidate-1.5.48';assert not target.exists()
shutil.copytree(parent['root'],target/'water_design_v1');root=target/'water_design_v1'
p=root/'manifest.yaml';manifest=yaml.safe_load(p.read_text('utf-8'))
manifest.update(version='1.5.48',description='Candidate: evidence-bound site analysis, functional alternatives and parameter-specific testing',
    description_notes='D51 independent review findings: distinguish surveyed conditions from investigation tasks; compare alternatives of the same engineering function; match tests to soil and parameter; do not add facilities or imply historical replay decisions are employer approvals. Not adopted.')
p.write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),'utf-8')
additions={
 'chapters/05-difficulty.md':'''\n## 现场事实与技术比较的复核\n
- 建筑物密度、通视障碍、交通条件与地层水位一样，都是需要项目资料证明的现场事实。没有实际调查成果，写需核实的对象、影响、处理路径和验证责任，不把常见风险写成既定现状，也不补资料不足的免责句。
- 比选对象须有相同工程功能与评价目标。形成完整挡水断面的堤型单独比较，岸坡防护型式另比，地基处理工法另比；不能把土堤、护岸和挡墙当作天然同级菜单。本章以问题与验证任务为主，不为凑篇幅列举结构工法。
- 试验必须对应土类、适用条件和需取得的参数；承载、强度、压缩与渗透参数分别确定获取方法，不用一份通用试验列表证明所有指标。\n''',
 'chapters/09-suggestions.md':'''\n## 建议的事实范围与验证\n
- 只围绕本次明确的治理内容提出建议。已有道路、桥涵、管线等衔接问题作为调查核对任务处理，不凭通用模板新增穿堤建筑物等建设任务。
- 勘察建议说明试验选择与土类、参数目标的对应关系，不把标准贯入或载荷等单项试验视为渗透、承载与压缩指标的通用证明。
- 工程数量实质差异集中完整披露，后文写分段复算、提资及成果核对动作，不反复并列冲突组数值。历史回放采用办法不等于发包人批准；批准投资控制额和分段工程数量不是同一种上限，不混用。
- 每条建议以具体动作、实施条件和可验证作用结束，不追加“以落实为契机、持续优化”等口号。\n''',
 'chapters/08-measures.md':'''\n## 资源检查的对象\n
测量仪器按适用要求检校或检定，勘探设备检查维护，计算机与计算软件验证运行及计算结果；不要把所有资源统一写成计量检定对象。\n''',
 'generation_brief.md':'''\n提交前检查现场事实与技术逻辑：建筑物密集、通视受限、地层水位等现状必须有项目依据；否则写调查对象和应对任务。堤身挡水结构、岸坡防护和地基处理按各自功能比较，不混列同组。试验按土类与所求参数选择，不让同一试验包办承载、变形和渗透指标。不新增资料未明确的工程设施；与既有设施的衔接写核对任务。历史回放的测试采用决定不能称为发包人批准。差异集中披露，后文写任务；检查维护、计量检校和软件验证区分对象。\n'''}
for rel,extra in additions.items():
    with (root/rel).open('a',encoding='utf-8') as f:f.write(extra)
s=skills.load_skill(root=target)
record={'version':s['version'],'root':str(target.resolve()),'content_hash':s['content_hash'],
    'parent_hash':parent['content_hash'],'files':s['files'],'adopted':False,'business_accepted':False}
(out/'candidate-1.5.48.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
print(s['version'],s['content_hash'])
