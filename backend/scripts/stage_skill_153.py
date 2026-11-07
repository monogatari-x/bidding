"""Next isolated candidate from the actual rev6 rejection; no promotion."""
from pathlib import Path
import json
import shutil
import sys
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

OUT = Path('var/quality/s2-implementation-2026-10-29')


def main():
    previous = skills.load_skill(root=OUT/'candidate-1.5.2')
    if previous['version'] != '1.5.2':
        raise RuntimeError('Wrong candidate baseline')
    parent = OUT/'candidate-1.5.3'
    target = parent/'water_design_v1'
    if parent.exists():
        raise RuntimeError('Preserve existing iteration; never overwrite')
    shutil.copytree(previous['root'], target)
    manifest = yaml.safe_load((target/'manifest.yaml').read_text('utf-8'))
    manifest.update(version='1.5.3', status='draft')
    (target/'manifest.yaml').write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding='utf-8')
    system = (target/'system.md').read_text('utf-8')
    system = system.replace('缺资料时列入待确认问题，不猜、不补、不把经验值写成项目事实。',
        '资料不足先区分投标前必备依据、我方履约应产生的成果及需外部提供的前置资料；按下述分类处理，不把全部工作输入列为待确认。')
    system = system.replace('一级章节先写“本章要回答什么”，再展开方法、组织、保障和成果；避免只堆口号。',
        '一级章节直接进入工作对象、技术路线和方法，再展开组织、保障和成果，不写编写目的或自证语。')
    system += '''

## 1.5.3候选：勘察设计投标方案中的资料与义务

资料状态分三类，正文反映取得路径和责任，不能把未完成设计当作无法投标：
- 投标前已需明确的约束：招标范围、服务期限、质量与交付要求，以及已承诺的人装资格和投入。先从有效条款和资源证据核实；真正冲突、歧义或承诺未落实进入open_questions，不能自行确认。
- 我方勘察设计履约应产生的成果：地形断面、地层及土工参数、设计洪水、施工期洪水、水位、糙率率定、冲刷和稳定验算等，按工作任务安排调查、测量、勘探、试验或计算形成，说明专业提资、复核及进度依赖。没有现成成果不是自动待确认问题，也不能一律要求发包人先提供；先收集可用既有成果，缺失部分由承担该任务的专业编制取得。
- 确需外部提供或确定的前置条件：有效基准点、测站原始资料取得权限、权属及批复资料、合同边界等，说明按合同接收或由我方调查收集的路径；只有实际妨碍投标承诺或任务范围的问题进入open_questions。资料收集、内部计算和后续正常设计工作不逐条冒充发包人决策。

合同已经明确的义务，即使由未来事件触发，仍属确定义务。例如审查意见修改、设计错误改正和合同约定的施工配合，不因审查尚未发生就列成需另行书面委托的可选工作。区分“确定义务的触发事件”和“范围未明的新增独立专题”，后者才需明确委托边界；引用以实际条款为准。

三级标题用给定名称，不增加数字前缀；表格必须有真实headers与rows。quote是正文当前块中需要证明的实际表述，不是另抄一段未出现在正文的来源句；作者概括用quote_type=paraphrase，直接摘录且两边逐字相符才用verbatim。quote_type只有这两个值；proposed_method属于claim_type，纯工作方法通常不需claim。

正文写正面、可执行的技术路径。不要将“不复制过时条款”“不虚构百分比”“不能先套定额再凑量”等对模型的编写要求变成投标正文；分别落实为编制时点核实适用依据、按工序统计能耗并比较方案、按图核量后选定额等实际动作。已在工程概况明确的规模、期限不在每一专业节反复重述。
'''
    (target/'system.md').write_text(system, encoding='utf-8')
    profile = yaml.safe_load((target/'professional_sections.yaml').read_text('utf-8'))
    interface = profile['river'][-1]
    interface['point'] += ' 既有合同的审查修改、错误改正等为确定义务（事件触发），不能因需发生审查而列作另行委托的条件任务。'
    (target/'professional_sections.yaml').write_text(yaml.safe_dump(profile, allow_unicode=True, sort_keys=False, width=110), encoding='utf-8')
    chapter = target/'chapters/02-scheme.md'
    chapter.write_text(chapter.read_text('utf-8') + '''

## 履约资料组织（1.5.3候选）

按“已有资料接收复核—现场调查或勘测补充—专业分析计算—独立检查—设计提资”写路径。设计任务本身应产生的成果要写由哪个专业、用什么资料方法取得，并交给哪个专业使用，不要求发包人先完成整套勘察设计。本次投标前的真实范围歧义和资源落实，与履约期间正常资料形成分别管理。

成果清单按合同确定任务与工作依赖列示。审查修改等确定义务注明触发时机，不能移为可选新增服务。设备型号数量缺证据时内部记录缺口；方法层仍说明所用设备类别、用途、检校、精度适配和备用安排，不用空表或一句“按合同配置”代替技术路径。
''', encoding='utf-8')
    source_path = target/'river_methods_sources.json'
    sources = json.loads(source_path.read_text('utf-8'))
    sources['version'] = '1.5.3'
    sources['candidate_1_5_3'] = {
        'status': 'not accepted; regenerate and formally review chapter',
        'baseline_revision': 'b0839ace-5b7d-4b01-89a8-c0c8f757d57b',
        'reference_anchors': ['p0828-p0900:资料任务与成果接口', 'p0901-p1205:测勘任务产出', 'p1229-p1614:分析与设计工作', 'p02601表4:设备'],
        'observations': ['rev6: repeated expected work outputs as missing inputs',
                         'rev6 s18b8: review amendment wrongly conditional',
                         'rev6 s1b8: caption-only table discarded',
                         'rev6 s16b9/s16b13/s17b3: internal constraints leaked'],
        'rules': ['C153-01 input responsibility', 'C153-02 triggered contractual obligation',
                  'C153-03 executable prose', 'C153-04 citation/table protocol'],
    }
    source_path.write_text(json.dumps(sources, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    candidate = skills.load_skill(root=parent)
    record = {'version': candidate['version'], 'content_hash': candidate['content_hash'],
              'root': str(parent.resolve()), 'formal_acceptance': False,
              'active_library_unchanged': True, 'river_sections': len(profile['river']), 'files': candidate['files']}
    (OUT/'candidate-1.5.3.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k:v for k,v in record.items() if k != 'files'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
