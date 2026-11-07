"""Freeze 1.5.41: concise upfront writing brief, after failed independent 1.5.40."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

OUT=Path('var/quality/s2-implementation-2026-10-29')
parent=skills.load_skill(root=OUT/'candidate-1.5.40')
assert parent['content_hash']=='01c3efe8a2c90ff4c5a2c52ec32b6ff502a7e8ad5e3cd2d8f0bb4525126ffe04'
target=OUT/'candidate-1.5.41'
assert not target.exists(), 'Do not overwrite frozen candidates'
shutil.copytree(parent['root'],target/'water_design_v1')
root=target/'water_design_v1'
manifest=yaml.safe_load((root/'manifest.yaml').read_text('utf-8'))
manifest.update(version='1.5.41',generation_brief_file='generation_brief.md',
    description='Candidate: short upfront writing brief in system, final generation input and professional repair',
    description_notes='D51: 1.5.40 independent drafts still copied internal writing limits into business prose. Preserve its eleven cards; add a compact generation brief read from this package, not hardcoded chapter text. No adoption or source-data changes.')
(root/'manifest.yaml').write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),'utf-8')
(root/'generation_brief.md').write_text('''你正在提交给评标人阅读的完整方案，正文应是成熟的工程技术文字。以下是生成要求，不是正文内容。

1. 直接陈述工程事实、工作安排与服务动作。例：“勘察设计文件编制与提交期限为30日。”不要写成“本工程购买的是……”“按招标文件载明为……”。示例数字只说明句式，实际期限必须从本项目有效事实取值。
2. 每段围绕具体工作展开，说明对象、步骤、岗位、检查或成果即可。把“不能编造、不得预设、无依据不写”等内部要求落实为真实的技术路径，不再把这些话写给评标人看。输出前逐段自查：含“本章不/本节不”“不预设”“不作无依据的预设”“不臆断”“不自行设定数字”“不编造数值”“不新增未经载明”“不承诺未购买成果”“以澄清为准”的自证句，均改写为实质内容；无实质内容则不写该句。保密、安全操作的真实禁止要求仍须写清。
3. 例如，不写“地下水位浅，成孔困难”或“不预设地下水结论”，而写“钻探时记录初见和稳定水位，结合河水位观测分析补排关系，向水工专业提交堤基渗流评价条件”。没有现场资料就用调查、测试、校核任务展开，绝不编造已踏勘、已调查结论。不同专业的内容要各自具体，不重复这一示例。
4. 依照当前合同与已核实的人员安排衔接服务阶段：成果提交期限约束哪些工作，后续施工配合由什么事件触发，分别写清。开始勘察设计通知不能冒充开始施工或后续到场通知；行政审查的外部耗时不能默认由投标人控制。不要解释“两个口径不能混为一谈”。
5. 具名人员表由人员投入章列示，后续服务直接写项目负责人组织哪些专业岗位、如何到场及处理问题。不要写“人员章”“本章不重复名单”“不另设部门”这类内部编写说明。没有具体响应时限时，写通知、受理、确认节点、调度到场与回复的工作流程，不讨论为什么没填小时数。
6. 合理化建议写具体改进和对应作用：哪个资料或专业接口容易返工，怎样前置核对或分批提资，满足哪些条件后实施、谁验证。避免“以建议为抓手、持续提升服务”等总结口号。工程量实质冲突一处完整披露并写已确认控制办法，后文只说对应任务。
7. 数值、单位、专名和标准编号使用有来源的准确写法；已有阿拉伯数字不要改成汉字数词、夹入英文数词或加“口径”尾巴。叙述使用中文；保留必要的专业缩写，不留下Hall、series等残词。真实事实不得通过改成方法或汉字数字绕过引用校验。
8. 来源、资料状态、待核证明及编写过程进入claims、open_questions或审阅记录。正文保留具体条件和实质差异，避免把内部审查清单改写成投标承诺或免责声明。按要求返回完整JSON，不输出自查说明。
''','utf-8')
candidate=skills.load_skill(root=target)
assert len(candidate['chapters'])==11 and candidate['generation_brief']
record={'version':candidate['version'],'root':str(target.resolve()),'content_hash':candidate['content_hash'],
        'parent_hash':parent['content_hash'],'files':candidate['files'],'adopted':False,'business_accepted':False}
(OUT/'candidate-1.5.41.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
print(candidate['version'],candidate['content_hash'])
