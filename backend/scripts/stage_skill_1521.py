"""D32 static preflight: remove an inherited conflict-writing contradiction."""
from pathlib import Path
import json, shutil, sys, yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills


def main():
    out=Path('var/quality/s2-implementation-2026-10-29')
    previous=json.loads((out/'candidate-1.5.20.json').read_text('utf-8'))
    assert skills.load_skill(root=previous['root'])['content_hash']==previous['content_hash']
    target=out/'candidate-1.5.21'
    if target.exists():raise RuntimeError('Refusing to overwrite a frozen candidate')
    shutil.copytree(previous['root'],target)
    package=target/'water_design_v1';path=package/'system.md';lines=path.read_text('utf-8').splitlines()
    assert sum(line.startswith('6. 数值差异') for line in lines)==1
    replacement='6. 数值差异按指标、对象和单位分别说明。实质冲突一处完整写出总量、分段、合计、差值和已确定采用办法，不添加免责句，不杜撰发包人正式澄清；末位精度内差异按已校验总量书写，分段保留原值，不重复解释舍入。不同指标的冲突不能混同。'
    path.write_text('\n'.join(replacement if line.startswith('6. 数值差异') else line for line in lines)+'\n',encoding='utf-8')
    path=package/'manifest.yaml';manifest=yaml.safe_load(path.read_text('utf-8'));manifest.update(version='1.5.21',description_notes='D32 overview/style candidate after static conflict-rule correction; personnel remains separate');path.write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),encoding='utf-8')
    skill=skills.load_skill(root=target)
    record=dict(root=str(target.resolve()),version=skill['version'],content_hash=skill['content_hash'],files=skill['files'],business_accepted=False,active_parent='1.5.14',parent='1.5.20 static-preflight only',personnel_candidate='1.5.19 remains separate')
    (out/'candidate-1.5.21.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8');print(record['version'],record['content_hash'])


if __name__=='__main__':main()
