"""Forward-test corrections after the 1.6.4 production run, without editing it."""
from pathlib import Path
import json,shutil,yaml

BASE=Path(__file__).resolve().parents[3]
record=json.loads((BASE/'workbench/data/response-20261112/current-release.json').read_text('utf-8'))
assert record['version']=='1.6.4'
source=Path(record['path'])/'payload/skills/water_design_v1'
target=BASE/'backend/skill_candidates/20261112-response-v165/water_design_v1'
assert not target.exists()
shutil.copytree(source,target)
manifest=yaml.safe_load((target/'manifest.yaml').read_text('utf-8'))
manifest.update(version='1.6.5',status='candidate',release_base_version='1.6.4',
    description='合同周期口径统一、相对日计划前置校验、整块作者概括引用定位及图文传输兼容')
for key in ('release_name','release_date','source_candidate_hash','release_notes'):manifest.pop(key,None)
(target/'manifest.yaml').write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False,width=100),'utf-8')
p=target/'generation_brief.md';text=p.read_text('utf-8')
text=text.replace('响应节点通过受理后确认处理安排来落实。只有本合同有确切依据时，才写当日、次日或若干小时答复、到场的时限承诺。质量与进度计划按成果提交期限安排我方可控节点，外部审查意见返回后再组织修改回复，不能把外部审批完成默认纳入我方可以控制的总天数。',
    '合同已规定的响应时限必须明确落实；未约定的独立到场或全部问题解决时限不得捏造。质量与进度计划覆盖合同要求的成果编制、校审、提交及修改配合，不承诺替发包人保证外部批准日期，也不将外部审查、批复或修改过程自行排除在合同总周期之外。发生合同约定的延误事由，按原条款及双方确认的实际影响处理。')
text=text.replace('进度表的提交节点以成果提交为止，外部审查返回后的回复另写触发与组织办法。',
    '进度表覆盖合同交付阶段，配合审查、修改的触发与组织办法一并写明；是否影响总周期和能否顺延按本合同原文，不自行另计天数或豁免。')
text+='''

## 引用和拟定计划的表达

作者概括优先采用整块定位的paraphrase：模型选block_id和实际来源，程序取得该块原文，不重抄正文或伪装逐字摘录。纯拟采取的方法与相对日安排不是已经发生的项目事实；工程参数、合同期限、证书及业绩仍须真实材料。
拟定进度表应完整覆盖合同总周期，写阶段起始/结束相对日、前置条件、成果和责任岗位。内部校审不能替代发包人内审与规划手续；不能写“修改不计入合同总天数”之类自行缩减义务的句子。
质量目标应提出可核验的成果验收条件，例如专业提资一致、图纸与计算对应、成果深度满足适用要求、校审问题关闭后提交；三级校审是保障措施，不能单独替代质量目标。不得编造合格率、获奖或已通过审查的业绩。
'''
p.write_text(text,'utf-8')
p=target/'chapters/17-quality-safety.md';p.write_text(p.read_text('utf-8')+'''

## 质量目标与措施分开

质量目标写成果能够怎样被验收：范围及深度符合采购要求，图算与专业接口一致，校审意见处理完成后提交。各项目标说明检查对象及交付记录，不用“三级校审”本身代替目标，也不编造合格率或已获批准结论。
''','utf-8')
p=target/'sources.md';p.write_text(p.read_text('utf-8')+'''

## 2026-11-12 方法边界复核

恒定流与非恒定流输入边界参考 HEC-RAS 官方 Hydraulic Reference Manual 的 Steady Flow Data：
https://www.hec.usace.army.mil/confluence/rasdocs/ras1dtechref/6.1/basic-data-requirements/steady-flow-data
仅吸收方法适用边界并自行表述，不据此核定本项目参数或中国规范的现行状态。
''','utf-8')
print(target)
