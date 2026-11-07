"""Candidate from professional reading of rev9; do not activate it."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills

OUT=Path('var/quality/s2-implementation-2026-10-29')


def main():
    previous=skills.load_skill(root=OUT/'candidate-1.5.5')
    parent=OUT/'candidate-1.5.6'
    if parent.exists():raise RuntimeError('Preserve existing candidate')
    target=parent/'water_design_v1';shutil.copytree(previous['root'],target)
    manifest=yaml.safe_load((target/'manifest.yaml').read_text('utf-8'))
    manifest.update(version='1.5.6',status='draft')
    (target/'manifest.yaml').write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),encoding='utf-8')
    path=target/'river_methods.yaml'
    methods=yaml.safe_load(path.read_text('utf-8'))
    methods['勘察设计设备配置与使用安排']+='''
设备检查按被测物理量和具体用途分别安排。流量计、水位计分别核查量程、计量状态和读数准确性；抽水试验的流量、水位和时间记录核对同步性、对应关系及稳定性，不把不同量纲的读数直接比较相等。载荷和位移量测也分别核查，联动试验再核对采集时序和记录对应。
进场核对适用的检定或校准要求、证书或记录及有效状态，作业前进行状态检查和现场校核。送检、校准、现场自检按用途分别落实，现场自检不冒称完成了另有要求的检定或校准；原表没有具体证明时，写进场前落实措施，不声明已经合格。
备用安排先按设备功能、任务精度、现有数量和同时作业面核对可调配资源。只有一台的设备，在同一时段不能既投入作业又作为已有备用；功能不同的经纬仪、全站仪等不笼统称为可直接互换。能错峰的写明共享条件，需补充的写检修、调拨或租赁等拟落实路径及责任，不编造已存在的备机、数量或到位日期。故障后先停用和核查受影响数据，再以满足任务要求且经核验的设备恢复工作。
'''
    methods['河道水力分析与水面线工作方案']+='''
责任主体写实际承担工作的专业或岗位。水文专业提供经复核的流量及适用工况，承担水力分析的专业负责断面建模、边界核验、求解和结果复核，水工及施工组织专业按任务接收成果；具体分工服从项目组织安排。文档章节只能作交叉引用，不能成为牵头、提资、批准或复核的执行主体。
建筑物尺寸、过流关系或边界依据缺失时，明确补测、资料接收或专题核验的取得路径，关键输入闭合后再形成正式计算。局部计算同样需要其几何、流量及边界条件，不能用局部计算字样绕过资料缺失；简化试算如确需开展，注明仅作量级或敏感性筛查及适用限制。
'''
    path.write_text(yaml.safe_dump(methods,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    profile_path=target/'professional_sections.yaml'
    profiles=yaml.safe_load(profile_path.read_text('utf-8'))
    for section in profiles['river']:
        if section['title']=='河道水力分析与水面线工作方案':
            for topic in section.get('subtopics',[]):
                if topic['title']=='成果表达及专业接口':
                    topic['point']+='；执行者为专业或岗位，章节只用于交叉引用，不能牵头或复核工作'
        if section['title']=='勘察设计设备配置与使用安排':
            for topic in section.get('subtopics',[]):
                if topic['title']=='检校与使用控制':
                    topic['point']+='；按被测物理量分别核查量程、准确性和计量状态，联动记录核同步与对应；检定、校准、自检按适用要求分开'
                if topic['title']=='调度与备用安排':
                    topic['point']+='；结合原表数量、同时作业面与设备功能论证，单台设备不能同一时段兼作已在用和已有备机，缺少备用时给拟落实路径'
    profile_path.write_text(yaml.safe_dump(profiles,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    source_path=target/'river_methods_sources.json'
    sources=json.loads(source_path.read_text('utf-8'));sources['version']='1.5.6'
    sources['candidate_1_5_6']={'status':'not accepted; real output and professional review required',
        'baseline_revision':'9705d51b-80f5-4049-99e1-a3884aa6f13d',
        'observed_blocks':['s5b2','s5b6','s5b15','s18b8','s18b9','s18b13'],
        'rules':['C156-01 physical quantity and linked measurement checks',
                 'C156-02 applicable verification calibration and field checks',
                 'C156-03 feasible reserves from quantity/function/concurrency',
                 'C156-04 professional roles versus document references',
                 'C156-05 local calculation still needs valid inputs'],
        'basis':'professional review of actual generated text; no new project parameter or mandatory legal standard asserted'}
    source_path.write_text(json.dumps(sources,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    candidate=skills.load_skill(root=parent)
    record={'version':candidate['version'],'content_hash':candidate['content_hash'],'root':str(parent.resolve()),
            'formal_acceptance':False,'active_library_unchanged':True,'river_sections':len(profiles['river']),'files':candidate['files']}
    (OUT/'candidate-1.5.6.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in record.items() if k!='files'},ensure_ascii=False))


if __name__=='__main__':main()
