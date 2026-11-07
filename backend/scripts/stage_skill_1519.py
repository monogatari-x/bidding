"""D31 follow-up to the rejected first merge run; keep previous candidates immutable."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills


def main():
    out = Path('var/quality/s2-implementation-2026-10-29')
    previous = json.loads((out / 'candidate-1.5.18.json').read_text('utf-8'))
    assert skills.load_skill(root=previous['root'])['content_hash'] == previous['content_hash']
    target = out / 'candidate-1.5.19'
    if target.exists():
        raise RuntimeError('Refusing to overwrite a frozen candidate')
    shutil.copytree(previous['root'], target)
    package = target / 'water_design_v1'
    path = package / 'manifest.yaml'
    manifest = yaml.safe_load(path.read_text('utf-8'))
    manifest.update(version='1.5.19', description_notes='D31 personnel rerun: explicit complete-outline policy and disjoint headcount check; candidate only')
    next(c for c in manifest['chapters'] if c['key'] == 'personnel')['outline_policy'] = 'refine_only'
    path.write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding='utf-8')
    path = package / 'chapters/06-personnel.md'
    with path.open('a', encoding='utf-8') as stream:
        stream.write('\n## 完整骨架与人数核对\n上述四节已经覆盖人员章，按原题逐项细化，不追加近义的“人员配置总体方案”或再次重复专业分工。完整具名表放在第一节，先表后说明，不能挪到后半章。各层人数按表逐行统计，不把项目负责人再计入专业负责人；分层合计必须等于总人数。人员专业背景与拟安排任务区分，不因拟安排协作就声称具备未证明的专业资质。\n')
    skill = skills.load_skill(root=target)
    assert skills.select_chapter_guidance('拟投入的勘察设计人员', skill=skill)['outline_policy'] == 'refine_only'
    record = dict(root=str(target.resolve()), version=skill['version'], content_hash=skill['content_hash'], files=skill['files'], parent='1.5.18', business_accepted=False)
    (out / 'candidate-1.5.19.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    print(record['version'], record['content_hash'])


if __name__ == '__main__':
    main()
