"""Remove S2-only engineering objects from general safety instructions; preserve frozen57."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills
base = Path('var/quality/s2-implementation-2026-10-29')
parent = skills.load_skill(root=base / 'candidate-1.5.57')
assert parent['content_hash'] == '29d66e358a2bc2590c7047675e724f6bfded2d85c872f00dd60d7430e8b20449'
target = base / 'candidate-1.5.58'
assert not target.exists()
shutil.copytree(parent['root'], target / 'water_design_v1')
root = target / 'water_design_v1'
m = yaml.safe_load((root / 'manifest.yaml').read_text('utf-8'))
m.update(version='1.5.58', description='Candidate: portable safety tasks selected by actual engineering objects',
    description_notes='D53 review: avoid applying S2 river embankment/dredging tasks to reservoir or irrigation samples. Safety instructions use confirmed contract objects and conditional engineering-type branches, without adding facilities, special operations or deliverables. Fresh independent run and export review remain required; not adopted.')
(root / 'manifest.yaml').write_text(yaml.safe_dump(m, allow_unicode=True, sort_keys=False), 'utf-8')
p = root / 'chapters/11-safety.md'
s = p.read_text('utf-8').replace('以本次明确的堤防、疏浚和加固任务分析工程自身、施工操作和运行安全。', '先从项目工程类型和已明确合同任务选取工程对象，再分析工程自身、施工操作和运行安全；河道治理的堤防/疏浚/加固、水库工程实际涉及的坝体/泄水/输水设施、灌排工程实际涉及的渠系/建筑物都是条件示例，只展开本项目已明确对象，不能据示例新增建设内容。')
s += '\n## 类型迁移与成果边界\n\n按本项目已明确任务选择调查、计算和安全交底对象；临水不是水上钻探，钻探不是坑探，技术安全分析不等于承诺额外独立安全专篇。具体专篇、专项报告、额外作业或审查任务须有实际合同依据。安全方法可共享，工程对象、人员、设备及阈值随项目输入核验，不能将河道样本固定设施搬到水库或灌排工程。\n'
p.write_text(s, 'utf-8')
p = root / 'safety_sections.yaml'; items = yaml.safe_load(p.read_text('utf-8'))
items[4]['point'] = items[4]['point'].replace('围绕已明确的河道堤防疏浚加固任务，', '按本项目工程类型和已明确的合同工程对象，')
items[4]['point'] += ' 河道、水库和灌排只展开各自实际工程，未知设施先调查，不从类型示例新增建设内容或独立安全专篇。'
p.write_text(yaml.safe_dump(items, allow_unicode=True, sort_keys=False), 'utf-8')
candidate = skills.load_skill(root=target)
for key in parent['chapters']:
    if key != 'safety': assert candidate['chapters'][key]['content'] == parent['chapters'][key]['content']
assert candidate['system'] == parent['system'] and candidate['generation_brief'] == parent['generation_brief']
(base / 'candidate-1.5.58.json').write_text(json.dumps({'version': candidate['version'], 'root': str(target.resolve()), 'content_hash': candidate['content_hash'], 'parent_hash': parent['content_hash'], 'files': candidate['files'], 'adopted': False, 'business_accepted': False}, ensure_ascii=False, indent=2), 'utf-8')
print(candidate['version'], candidate['content_hash'])
