"""Candidate driven by rev8's 14/46 excerpt and audit prose leakage."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills

OUT=Path('var/quality/s2-implementation-2026-10-29')


def main():
    previous=skills.load_skill(root=OUT/'candidate-1.5.4')
    parent=OUT/'candidate-1.5.5'
    if parent.exists():raise RuntimeError('Preserve the existing candidate')
    target=parent/'water_design_v1';shutil.copytree(previous['root'],target)
    manifest=yaml.safe_load((target/'manifest.yaml').read_text('utf-8'))
    manifest.update(version='1.5.5',status='draft')
    (target/'manifest.yaml').write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),encoding='utf-8')
    system=target/'system.md'
    system.write_text(system.read_text('utf-8')+'''

## 1.5.5候选 业务正文与审阅控制分开

正文按本项目编制时点写可提交的工作方案。人工采用、数据库录入、历史回放、规则验证、原正式稿等属于内部审阅过程，不是工程事实，说明留在审阅记录与引用元数据，不写进业务正文。编制截止日只决定可使用资料的范围，不表示有人在该日确认方案、检定设备或实施工作，不能把该日期拼成事件日期。

真实工程数量的原始差异属于业务内容，仍须在范围说明中一处明确交代总量、各分段、合计、差值及本次采用办法；这与不叙述内部审阅过程并不矛盾。后文按已确定总控口径推进，不逐节重复资料冲突，也不杜撰发包人的正式澄清。

提供完整结构化设备表时，原表名称、型号规格、数量、用途逐项保留，可分组展示但不能选摘、合并、改数量或擅加单位。任务适配、检校、调度写为另列或简短说明；篇幅用于清单本身，不通过遗漏项目压缩。所需性能和试验项目按设备实际能力匹配，资料不能证明的性能不能由型号名称推定。
''',encoding='utf-8')
    profile=yaml.safe_load((target/'professional_sections.yaml').read_text('utf-8'))
    profile['river'][0]['include_adopted_numeric_bases']=True
    profile['river'][0]['point']+=' 工程范围说明以完整业务段落交代已给定的数量差异与采用办法，不叙述内部确认过程或虚构确认日期。'
    equipment=next(s for s in profile['river'] if s['title']=='勘察设计设备配置与使用安排')
    equipment['resource_kind']='equipment'
    equipment['point']='按照完整业务资源表输出全部设备记录。表头用设备名称、型号规格、原表数量、原表用途，可另加任务适配或核查措施列。正文直接写拟投入清单及使用、检校、调度措施；来源和审阅过程由claims及内部记录承载。'
    equipment['target_length']='原表全项清单不受字数压缩，另写必要的用途适配、检校和调度措施'
    equipment['subtopics'][0]['point']='完整保留业务资源表所有记录及四个原表核对字段；任务适配另列或分组说明，字段缺损保持原值，具体能力须有来源'
    (target/'professional_sections.yaml').write_text(yaml.safe_dump(profile,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    methods_path=target/'river_methods.yaml'
    methods=yaml.safe_load(methods_path.read_text('utf-8'))
    methods[equipment['title']]='按结构化业务资源表逐项列全原字段，另说明各类设备的适用任务、进场前检校、使用维护与备用调度。原表缺少的性能或状态由实施前核验安排说明，不杜撰已确认、已检定等既成事件。'
    methods_path.write_text(yaml.safe_dump(methods,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    source_path=target/'river_methods_sources.json'
    sources=json.loads(source_path.read_text('utf-8'));sources['version']='1.5.5'
    sources['candidate_1_5_5']={'status':'not accepted; full chapter generation/review required',
        'baseline_revision':'b6c333c2-4e93-4bc3-af61-dbc4914634b2',
        'observations':['rev8 s18b11 retained only14of46 resource rows',
                        'core evidence text capped2500characters; not the whole equipment source',
                        'rev8 s18b2 leaked replay prose and assigned cutoff date to confirmation event',
                        'rev8 did not fully disclose adopted numerical difference'],
        'rules':['C155-01 complete structured resource table','C155-02 audit and business separation',
                 'C155-03 cutoff date is not event date','C155-04 one complete scope disclosure'],
        'project_numbers_in_rules':False}
    source_path.write_text(json.dumps(sources,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    candidate=skills.load_skill(root=parent)
    record={'version':candidate['version'],'content_hash':candidate['content_hash'],'root':str(parent.resolve()),
            'formal_acceptance':False,'active_library_unchanged':True,'river_sections':len(profile['river']),'files':candidate['files']}
    (OUT/'candidate-1.5.5.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in record.items() if k!='files'},ensure_ascii=False))


if __name__=='__main__':main()
