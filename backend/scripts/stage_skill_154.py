"""Resource response and adopted-basis candidate after rev7 review; keep isolated."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills

OUT=Path('var/quality/s2-implementation-2026-10-29')


def main():
    previous=skills.load_skill(root=OUT/'candidate-1.5.3')
    parent=OUT/'candidate-1.5.4'
    if parent.exists():raise RuntimeError('Preserve frozen candidate; do not overwrite')
    target=parent/'water_design_v1'
    shutil.copytree(previous['root'],target)
    manifest=yaml.safe_load((target/'manifest.yaml').read_text('utf-8'))
    manifest.update(version='1.5.4',status='draft')
    (target/'manifest.yaml').write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),encoding='utf-8')
    path=target/'system.md'
    path.write_text(path.read_text('utf-8')+'''

## 1.5.4候选：资源响应与已明确采用口径

- 核心方案的设备配置是独立响应内容。按已提供且与本次编制时点匹配的资源证据，列真实设备名称、型号规格、数量和用途，再对应测量、勘探、试验、计算制图与成果交付说明适配关系、检校和备用调度。设备资源不能由人员名单代替；有设备证据时不能反复声称全部型号数量未提供。
- 历史回放的原正式稿资源若已有明确人工采用决定，按决定用于该历史时点的安排，保留型号等已知疑点，不能据此证明今天仍可投入。原表名称、数量和规格保持可回查，未载明的检定日期、性能等级、设备单位或调度安排不编造；进场前拟完成的检校写工作措施，不冒称已取得合格证明。
- 数值存在算术差异但已有明确采用决定时，正文按决定交代总控口径、保留分项原值并披露差异，不反复要求重新选择。原始冲突仍登记，不写已经吻合、数学闭合，也不把历史回放采用决定称为正式招标澄清。无采用决定时仍保留未决状态。
- claims是顶层数组，不能作为type=claim混进blocks；不得用不支持的块类型暗示已经提供图形或公式。所有表格必须有真实表头、数据行，来源对应当前表格内容。
''',encoding='utf-8')
    profile=yaml.safe_load((target/'professional_sections.yaml').read_text('utf-8'))
    section={'title':'勘察设计设备配置与使用安排','strict_structure':True,'max_tokens':16000,
             'target_length':'按有效清单列全必要条目，另写用途适配与检校调度，避免反复重复设备表',
             'point':'这是核心方案评分响应，先按已确认采用的设备来源列真实清单；说明来源时点，区分已确认历史安排与现时可用性。资料疑点不得被数量表掩盖。',
             'subtopics':[{'title':'设备清单与任务匹配','point':'按有效来源列名称、规格、数量、用途；勘测、钻探试验、内业计算制图分别适配，不能编造条目或改设备数量'},
                          {'title':'检校与使用控制','point':'按任务精度和设备用途说明检定校准、进场检查、使用维护和记录；未取得的证明用实施前控制措施表达'},
                          {'title':'调度与备用安排','point':'根据专业工作依赖说明共享、调度和备用路径，具体备用数量和到位日期须有依据'}]}
    profile['river'].insert(-1,section)
    replacements={'不复制过时防疫条款':'按编制时点核对卫生政策适用性',
                  '不虚构百分比':'按工序和设备取得能耗依据后比较效果',
                  '未计算不写经济/财务已可行':'评价结论依据完成并经核验的计算与参数'}
    for item in profile['river']:
        for topic in item.get('subtopics',[]):
            for old,new in replacements.items():topic['point']=topic['point'].replace(old,new)
    (target/'professional_sections.yaml').write_text(yaml.safe_dump(profile,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    methods=yaml.safe_load((target/'river_methods.yaml').read_text('utf-8'))
    for title in methods:
        for old,new in replacements.items():methods[title]=methods[title].replace(old,new)
    methods[section['title']]='\n'.join(topic['point'] for topic in section['subtopics'])
    (target/'river_methods.yaml').write_text(yaml.safe_dump(methods,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    source_path=target/'river_methods_sources.json'
    sources=json.loads(source_path.read_text('utf-8'));sources['version']='1.5.4'
    sources['candidate_1_5_4']={'status':'not accepted; formal chapter review required',
       'baseline_revision':'92573de4-1d54-4df2-92f1-bcac446244ff',
       'reference_anchors':['p2601/tbl0004:设备配置','原招标评分:设备合理齐全独立计分'],
       'rules':['C154-01 resource evidence response','C154-02 temporal resource boundary',
                'C154-03 adopted basis versus arithmetic conflict','C154-04 strict body schema'],
       'no_project_quantities_in_rules':True}
    source_path.write_text(json.dumps(sources,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    candidate=skills.load_skill(root=parent)
    record={'version':candidate['version'],'content_hash':candidate['content_hash'],'root':str(parent.resolve()),
            'formal_acceptance':False,'active_library_unchanged':True,'river_sections':len(profile['river']),'files':candidate['files']}
    (OUT/'candidate-1.5.4.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in record.items() if k!='files'},ensure_ascii=False))


if __name__=='__main__':main()
