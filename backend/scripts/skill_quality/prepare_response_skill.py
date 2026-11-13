"""Build 1.6.4 from the audited 1.6.3 release, leaving archives immutable."""
from pathlib import Path
import json
import shutil
import yaml

BASE = Path(__file__).resolve().parents[3]
record = json.loads((BASE/'workbench/data/skill-basis-20261112/current-release.json').read_text('utf-8'))
source = Path(record['path'])/'payload/skills/water_design_v1'
target = BASE/'backend/skill_candidates/20261112-response-v164/water_design_v1'
assert not target.exists(), 'Candidate already exists; edit it instead of resetting it'
shutil.copytree(source, target)
manifest = yaml.safe_load((target/'manifest.yaml').read_text('utf-8'))
assert manifest['version'] == '1.6.3'
manifest.update(version='1.6.4', status='candidate', release_base_version='1.6.3',
    updated_at='2026-11-12', semantic_requirement_routing=True,
    description='统一章节要求分配、合同响应、拟定进度与真实资源缺项处理')
for key in ('release_name','release_date','source_candidate_hash','release_notes'):
    manifest.pop(key, None)
(target/'manifest.yaml').write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False, width=100), 'utf-8')
old = '只给洪峰不足以支撑调洪、施工导流和水面线分析'
new = ('调洪演算及采用非恒定流分析的施工导流、水面线计算应有相应洪水过程；'
       '恒定流分析可使用对应工况的洪峰或瞬时流量，并同时具备断面、糙率与边界条件，不能一概要求完整过程线')
path = target/'river_methods.yaml'
text = path.read_text('utf-8'); assert old in text
path.write_text(text.replace(old, new), 'utf-8')
brief = '''

## 采购响应与可执行计划

- 每章以实际分配的评分、服务和合同要求逐项响应，标题和专业方法不能替代要求。已给出的条款不得写成“未明确”。合同原文优先于蓝图中的泛化解释。
- 收到通知后的处理意见时限、现场服务义务按原条款落实；不扩大为全问题解决时限，不任意另行确认已经明确的时限。
- 区分内部校审、发包人内审、规划手续和外部审查。施工图启动必须满足合同前置条件；审批不可控不等于其时间可统一排除在总周期之外，顺延按合同事由及确认程序处理。
- 合同周期、项目规模、人员资格和业绩属于既定事实；拟实施阶段安排属于投标方案。有总周期时提出拟定相对日、责任岗位、前置条件、专业提资、校审与成果节点，明确是拟安排，不冒充采购指定天数。
- 进度章围绕计划、关键依赖、资源投入与纠偏展开，合并同义原则小节。不能用反复“统筹、协调、复核”代替阶段安排。
- 人员和履约响应以真实名单、证书、在职证明、合同或中标通知书为依据；资料未提供时列材料缺项，不能用“如何核验、如何填写”的说明文冒充已完成响应，也不把历史岗位当本次已确认投入。
- 水文流量依据是流域、雨洪或实测流量资料；水位分析衔接地形断面、流量、糙率与边界条件。地质参数不能单独推出设计水位和流量。
'''
path = target/'generation_brief.md'; path.write_text(path.read_text('utf-8')+brief, 'utf-8')
review = '''

## 本次采购的响应审查

核对合同原文和适用要求：已有响应时限不得称缺失；外部审查不可控不得改成全时段工期豁免；发包人内审与规划手续不得用内部复核代替。引用原条款已规定的顺序不能判成擅加义务。
进度必须有标为拟定的阶段计划、依赖和成果节点；不要因相对日未出现在采购原文就判为捏造合同日期。人员和业绩缺真实材料时，简短待补清单优于填充性说明文，且仍为未完成状态。
区分恒定与非恒定流分析需要的输入，不要求所有水面线计算都有完整洪水过程。表格序号不是工程参数，角色枚举中的重复专业名称不自动构成病句。
'''
path = target/'quality_review.md'; path.write_text(path.read_text('utf-8')+review, 'utf-8')
print(target)
