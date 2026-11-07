"""D31: merge reviewed candidates without replacing the active skill."""
from pathlib import Path
import json
import shutil
import sys
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

OUT = Path('var/quality/s2-implementation-2026-10-29')


def main():
    parent = OUT / 'candidate-1.5.18'
    if parent.exists():
        raise RuntimeError('Refusing to overwrite a frozen candidate')
    source = OUT / 'candidate-1.5.17'
    assert skills.load_skill(root=source)['content_hash'] == 'c0cd5e96d248f98fbbd4c58628d1d85e354a6d769700bd96badf317b442ed03e'
    shutil.copytree(source, parent)
    target = parent / 'water_design_v1'
    org = (OUT / 'candidate-1.5.15/water_design_v1/chapters/01-org.md').read_text('utf-8')
    org = org.replace('公司技术委员会—项目组—专业组三级支撑。', '可拟设技术咨询支撑、项目组与专业组；仅在单位资料支持时写已有公司技术委员会。')
    (target / 'chapters/01-org.md').write_text(org, encoding='utf-8')
    personnel = '''# 拟投入的勘察设计人员

## 章节用途
呈现完整具名人员及各专业、各阶段安排。组织机构和制度已有专章时只简短衔接，不重写机构、保密和技术路线。

## 推荐二级结构
1. 拟投入的勘察设计人员
2. 专业分工与接口
3. 分阶段人员投入安排
4. 资格核验与人员调整

## 人员及证据纪律
''' + org.split('## 拟投入人员章', 1)[1].strip() + '''

## 编写与验收
- 完整原表为核心：按原始列名和行序保留岗位、姓名、职称、专业、证书字段及号码；原表的序号、人数或其他人的年龄不能作为新增年限、年龄、资格字段的证据。新增字段必须另有逐人依据。
- 职责逐人或逐专业对应表内岗位，技术人员明确协作专业；若列汇报关系，上级必须是同表实际节点，不用“相应专业负责人”充当节点。不增设无依据的公司技术委员会、管理部门或既有制度。
- 有资料的现有安排直接写；拟采取的组织措施写“拟设置/拟安排”。不将拟议措施写成公司既有事实。
- 成果和人员投入严格服从本合同服务阶段；不自动增加投资估算、可研编制等未购买成果。设计提交阶段与后续施工服务分列。
- 表后分工和阶段矩阵只补充安排，不重复抄证书全表。软字数目标用于压缩重复，不用于删减原表成员；招标文件明确限制时另行严格核对。
- 当前可用性、资格有效期和岗位授权的缺口进入待确认清单，不伪造已落实事实；历史样本采用决定不更新今天的人员库状态。
'''
    (target / 'chapters/06-personnel.md').write_text(personnel, encoding='utf-8')
    manifest = yaml.safe_load((target / 'manifest.yaml').read_text('utf-8'))
    manifest.update(version='1.5.18', description_notes='D31 reviewed merge: personnel card, scoped direct writing, evidence and technical conditions; candidate only')
    manifest['chapters'].append(dict(key='personnel', title='拟投入的勘察设计人员', file='chapters/06-personnel.md', keywords=['拟投入的勘察设计人员', '勘察设计人员', '人员安排', '人员配置', '设计人员', '人员']))
    (target / 'manifest.yaml').write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding='utf-8')
    path = target / 'system.md'
    text = path.read_text('utf-8')
    replacements = {
        '7. **禁防御性表述**': '7. **直接表达**：删除空泛的来源前缀、重复免责和资料状态自述，直接写已有事实与拟开展的工作。必要的技术条件、适用范围、合同边界、数值冲突和采用口径必须保留；不以禁词命中数代替专业判断。',
        '8. **数据直接陈述**': '8. **数据与来源**：正文先写事实和数字，必要时句末注明来源机构与年度，同时保留结构化引用。每项数字应由所引证据准确支持到对象、指标、年份和单位；区域数据不冒充工程实测数据，其他工程的批复不冒充本项目批复。',
        '9. **不确定的就不写**': '9. **资料缺口**：缺乏依据的可选区域介绍可以省略；招标必答、设计必要输入和专业适用条件不可静默省略，写清拟开展的调查与复核，缺口登记待确认清单。不为凑标题编造事实，也不删除重要条件来制造确定语气。',
        '10. **正面表述调查计划**': '10. **调查计划**：直接说明拟开展的调查、测量、勘察和水文复核的内容、范围与目的；未调查的现状不得写成已查明。重要工程参数必须保留其必要输入和确定条件。',
        '11. **规模数据按实际方案格式陈述**': '11. **规模表达**：按总量和分段清楚陈述，数值冲突一处交代总量、分段、合计、差值与已确认采用办法；测试采用不等于发包人澄清。不以简化文风为由删掉条件、冲突数字或实质限定。',
    }
    for prefix, replacement in replacements.items():
        lines = text.splitlines()
        assert sum(line.startswith(prefix) for line in lines) == 1, prefix
        text = '\n'.join(replacement if line.startswith(prefix) else line for line in lines) + '\n'
    text = text.replace('末尾不写取舍说明；末位精度内的差异按总量口径直接书写，不解释舍入原因。', '一处简明写明已采用办法；不得无依据认定舍入，不删除关键条件。')
    text = text.replace('后文按总量推进，不逐节重复，也不杜撰发包人的正式澄清。', '一处说明经确认的采用办法，后文按该办法推进，不逐节重复，也不杜撰发包人的正式澄清。')
    text += '\n## 引用范围与派生指标\n引用已批复成果时注明工程全称、时间与范围，不因同处一个县或同一流域就认定与当前标段存在承继、接口或重叠关系。不能确定关系的只作区域背景，不承诺开展未购买阶段。派生数字须有可核验输入、计算关系与标识，不能借近似数或同值的无关字段冒充原始证据。\n'
    path.write_text(text, encoding='utf-8')
    path = target / 'chapters/00-overview.md'
    text = path.read_text('utf-8').replace('有几类写几类。', '有几类写几类。12类是检索和审阅清单，按工程相关性展开，不为了凑满12节挤占工程现状与必要性；招标必答和必要输入的缺口须进入待确认清单。')
    text += '\n## 引用与技术条件\n本章不得将其他项目已批复的工程规模、投资或批复关系写成本次招标对象的事实。社会经济指标逐项注明统计年度并引用准确证据，不能用同页其他指标替代收入证据。数据可直接陈述，但须保留可追溯引用、实质差异与必要的适用条件。\n'
    path.write_text(text, encoding='utf-8')
    skill = skills.load_skill(root=parent)
    assert skills.select_chapter_guidance('拟投入的勘察设计人员', skill=skill)['key'] == 'personnel'
    record = dict(root=str(parent.resolve()), version=skill['version'], content_hash=skill['content_hash'], files=skill['files'], business_accepted=False, parents=['1.5.15', '1.5.17'])
    (OUT / 'candidate-1.5.18.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(record, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
