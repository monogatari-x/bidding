"""Stage an isolated candidate from observed output differences; do not activate the library."""
from pathlib import Path
import json
import shutil
import sys

import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

OUT = Path('var/quality/s2-implementation-2026-10-29')


def main():
    skill = skills.load_skill()
    if skill['version'] != '1.5.1':
        raise RuntimeError('Candidate must start from frozen 1.5.1')
    parent = OUT/'candidate-1.5.2'
    target = parent/'water_design_v1'
    if target.exists():
        raise RuntimeError('Candidate exists; preserve it and use a new iteration')
    shutil.copytree(skill['root'], target, ignore=shutil.ignore_patterns('versions', '__pycache__'))
    manifest = yaml.safe_load((target/'manifest.yaml').read_text('utf-8'))
    manifest['version'], manifest['status'] = '1.5.2', 'draft'
    (target/'manifest.yaml').write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding='utf-8')
    system = (target/'system.md').read_text('utf-8')
    system = system.replace('没有依据的数值会被系统替换为【待核实】', '没有依据的数值须补来源或删除无依据语句，并将资料缺口记录到内部问题清单')
    system = system.replace('单位不得混用（m/mm、m³/s、%、‰）', '同一指标的单位换算与口径须一致，不同指标可分别使用合适单位')
    system = system.replace('正文需要该数值时写“按招标文件载明（见待确认事项）”或直接省略', '没有资料支撑的具体断言先补证据或删除对应语句，不用合同短语替换数字')
    system += '''

## 候选优化约束 1.5.2

- 章节质量按适用子主题及实质论述判断，专业节须按给定三级主题分别展开；标题下面写对象、方法、选用条件、复核和成果，不以换几个标题撑结构。
- 范围判断区分明确纳入、明确排除和尚未确定。合同只概称某阶段勘察设计，不等于所有专题和后续服务均被排除；无明确排除依据，不写“专题/后续阶段一律不在合同范围”。条件性专业写与主体设计的衔接及启动条件，不冒称另有独立采购或审批任务。
- 同一比选表比较同一层级的候选：堤线方案、堤型结构、地基处理分别比较。比选堤型时行列应是实际候选结构，退堤是布置条件、加固是配套措施，不能与土堤/挡墙并列成同组候选。推荐按资料和约束形成，不预设最优。
- 内部防虚构要求转化为正面技术工作路径，例如说明取样、试验、模型和检查，不把“本节不填写”“不得凑参数”“不能替代”等编写约束逐句抄入正文。真实适用条件仍须写清。
- 作者概括的引用用paraphrase；直接引用才用verbatim并逐字对应原文。纯拟采取的方法和组织安排不伪装成项目既有事实或招标原句，不强造外部引文。
'''
    (target/'system.md').write_text(system, encoding='utf-8')
    profile = yaml.safe_load((target/'professional_sections.yaml').read_text('utf-8'))
    topic_map = {
      '水文资料分析与洪水成果复核': [
          ('资料条件与计算分区', '流域、测站、断面和系列质量及代表性'),
          ('设计洪水方法选择', '频率分析、暴雨径流和比拟等按资料条件选用，写出采用理由和复核'),
          ('分期洪水与支沟排涝', '分别说明对象、时段、频率、产汇流与排水边界，非同一套成果互套'),
          ('泥沙任务与成果复核', '有适用任务时区分悬移质/推移质，说明实测或区域资料适用性和成果接口，不照搬模数')],
      '河道水力分析与水面线工作方案': [
          ('断面与边界资料', '现状和拟建几何、流量、基准、糙率及边界出处'),
          ('流态与控制关系', '渐变流、急变流、堰闸桥涵等按条件选择关系'),
          ('水面线计算与验证', '求解路径、损失、控制断面、对照和敏感性'),
          ('成果表达及专业接口', '条件表、纵剖成果、异常说明与堤顶/防冲接口')],
      '堤线堤型与地基处理方案比选': [
          ('堤线与行洪空间', '布置方案比较、上下游和左右岸衔接、占地与行洪约束'),
          ('堤型结构比选', '比较同层级实际结构候选，不用退堤、地基加固充当堤型'),
          ('地基处理比选与衔接', '按地质问题另比较工法、验证条件及与堤型配套关系'),
          ('推荐条件与成果', '列采用条件、取舍理由和需要验证的输入，不无依据定优')],
    }
    for section in profile['river']:
        if section['title'] in topic_map:
            section['strict_structure'] = True
            section['subtopics'] = [{'title': t, 'point': p} for t, p in topic_map[section['title']]]
    methods = yaml.safe_load((target/'river_methods.yaml').read_text('utf-8'))
    methods['堤线堤型与地基处理方案比选'] += '\n比选层级：先比较堤线布置，再以同层级结构候选比较堤型，地基处理另表。可按实际条件提出斜坡式、重力式护岸或复合结构等候选，每行应为清楚的结构方案，填土地质/行洪/占地/施工/维护的条件与利弊；不得把地基加固段作为与堤型平级的候选。\n'
    extra = [
      ('排涝与穿堤建筑物设计', 'p1273-p1282、p1602-p1614', [
       ('排涝对象与控制条件', '查保护区、地形、排水分区、外河水位及既有出路，区分排涝和主河设计洪水'),
       ('排水方式与建筑物', '按内外水位、排水时机选择自排或其他必要方式，复核涵管/箱涵过流和防倒灌，衔接堤防防渗与地基'),
       ('复核与成果', '校核对象、频率、历时、内外水位和布置，形成排涝流量、建筑物图表及专业接口')]),
      ('施工组织与导流设计', 'p1631-p1724', [
       ('施工条件与总布置', '交通、工作面、料源、堆弃场和生产生活设施，按主体工程与占地环境约束比较布置'),
       ('导流与基坑排水', '选择施工时段和分期洪水、分段围堰与过流方式，复核稳定、防渗、排水和拆除衔接，不把临时工况混为永久标准'),
       ('主体工艺与进度', '按开挖回填、混凝土和穿堤工程说明设计对工艺的控制要求、顺序、强度及资源匹配，不冒称承担施工作业'),
       ('成果与安全接口', '总布置、导流、施工方法和总进度图表与工程量，向造价、征地、水保、环保交付条件')]),
      ('安全监测与工程管理设计', 'p1615-p1630、p1725-p1768', [
       ('监测项目与布点', '按结构、地质和运行风险选择位移、水位、渗流或冲刷监测，说明测点代表性与控制网'),
       ('管理条件与运行要求', '按适用依据确定管理保护范围、通道和设施，说明巡查及异常报告接口，不直接抄固定范围/频次'),
       ('成果与复核', '监测布置、设施清册、技术要求及管理设计，核与主体结构、测量和概算的一致性')]),
      ('建设征地与相关专项衔接', 'p1769-p1983', [
       ('范围与实物调查', '以主体布置、施工和管理设计划定永久/临时边界，调查权属、地类及受影响设施并组织核对'),
       ('处理与恢复方案', '按真实影响论证补偿、迁改或恢复的技术路径；是否涉及移民安置按调查判别，不套用水库淹没标准'),
       ('依据与成果', '核适用时点政策及资料，形成调查表、范围图、处理方案和投资接口；不预设补偿费率与人口')]),
      ('水土保持工作方案', 'p1984-p2105', [
       ('责任范围与预测', '按永久和临时扰动范围、时段及地表条件划分预测单元，说明资料和方法的适用性'),
       ('分区措施与衔接', '表土、排水拦挡、沉沙、植被恢复等按地形和施工布置配置，与主体已有措施核对避免重复'),
       ('监测与成果', '明确拟形成的分区措施、监测建议和投资资料，独立专题报批或监测服务是否另需委托以实际合同为准')]),
      ('环境保护工作方案', 'p2106-p2324', [
       ('环境现状与保护对象', '识别水环境、生态、居民及其他敏感对象，依据调查和公开资料，不预先宣称无敏感点'),
       ('影响路径与措施', '分析施工生产/生活污水、粉尘噪声、弃渣危废及生态影响，论证处理回用或合规去向及措施接口'),
       ('管理监测与成果', '说明设计措施、管理责任、监测建议和费用接口，核目标与措施一致，不把未经检测的达标结论当事实')]),
      ('劳动安全卫生与节能设计', 'p2325-p2516', [
       ('风险识别与设计措施', '按临水、高处、边坡基坑、电气机械及交通等实际对象识别危险，提出设计防护与应急接口'),
       ('职业卫生与施工条件', '按噪声粉尘、饮水卫生和作业环境选择措施，区分设计职责和施工单位实施，不复制过时防疫条款'),
       ('能耗与节能', '按建设/运行阶段识别主要耗能环节，比较设备工艺、布置运输和辅助系统，说明节能依据与成果，不虚构百分比')]),
      ('工程概算与经济评价', 'p2517-p2600', [
       ('概算输入与编制', '核工程量、图纸、施工方法、价格时点、适用定额和费用依据，区分主体及配套投资'),
       ('费用效益与评价边界', '按工程任务判断评价要求，区分国民经济与财务评价，分析防洪及其他有依据效益，参数来源明确'),
       ('复核与成果', '量价费交叉核对、专业措施与投资不重漏，形成概算和适用评价成果；未计算不写经济/财务已可行')]),
    ]
    interface = profile['river'].pop()
    for title, anchors, topics in extra:
        profile['river'].append({'title': title, 'strict_structure': True,
             'point': '按主体工程设计的相关性及合同要求说明本专业工作方法，分清已明确任务、条件性任务和需确认的独立专题；不无依据整体排除，也不扩大采购承诺。',
             'subtopics': [{'title': t, 'point': p} for t, p in topics]})
        methods[title] = '\n'.join(p for _, p in topics) + '\n每项写清输入、具体操作、采用条件、复核及交付接口；方案方法不冒充已经完成的调查或计算，规范和政策须按编制时点核实。'
    interface['point'] += ' 对未明确范围的专题和后续服务不得笼统宣称不在合同内；成果清单区分确定任务、条件性任务和待核事项，并与本章各专业对应。'
    profile['river'].append(interface)
    (target/'professional_sections.yaml').write_text(yaml.safe_dump(profile, allow_unicode=True, sort_keys=False, width=110), encoding='utf-8')
    (target/'river_methods.yaml').write_text(yaml.safe_dump(methods, allow_unicode=True, sort_keys=False, width=110), encoding='utf-8')
    sources = json.loads((target/'river_methods_sources.json').read_text('utf-8'))
    sources['version'] = '1.5.2'
    sources['candidate_1_5_2'] = {'status': 'not accepted; formal chapter regeneration/review required',
         'baseline_revision': 'bde7587a-5392-4fa0-b681-1da4cac02676',
         'changes': ['professional subtopic contract', 'same-level alternatives', 'scope tri-state',
                     'remove stale placeholder/unit instructions', 'conditional supporting disciplines'],
         'supporting_profession_anchors': {t: a for t, a, _ in extra}}
    (target/'river_methods_sources.json').write_text(json.dumps(sources, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    candidate = skills.load_skill(root=parent)
    record = {'version': candidate['version'], 'content_hash': candidate['content_hash'],
              'root': str(parent.resolve()), 'formal_acceptance': False, 'active_library_unchanged': True,
              'river_sections': len(profile['river']), 'files': candidate['files']}
    (OUT/'candidate-1.5.2.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in record.items() if k != 'files'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
