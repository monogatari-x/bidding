"""Freeze 1.5.44 from the explicit findings on independent 1.5.43 drafts."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
out=Path('var/quality/s2-implementation-2026-10-29')
parent=skills.load_skill(root=out/'candidate-1.5.43')
assert parent['content_hash']=='7793af26777fcdb86fbea0da63c0ea7fb655289db6796aee2e2bcb171cbd327c'
target=out/'candidate-1.5.44'; assert not target.exists()
shutil.copytree(parent['root'],target/'water_design_v1'); root=target/'water_design_v1'
p=root/'manifest.yaml'; manifest=yaml.safe_load(p.read_text('utf-8'))
manifest.update(version='1.5.44',description='Candidate: quality conformity, conditional geology and scope-preserving optimisation',
    description_notes='D51 findings on 1.5.43: nonconforming design deliverables cannot be released by concession; do not assert gravel strata without evidence; do not ban all alignment alternatives then propose them. Previous frozen packages unchanged; not adopted.')
manifest['generation_review_phrases']+=['让步接收','一律不作为建议提出','时限在合同中无明确约定']
p.write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),'utf-8')
additions={
 'chapters/08-measures.md':'\n## 成果符合性\n\n不合格的勘察设计成果经返工、修改或补充勘察后重新校审，符合合同质量要求才可放行。不得将制造业产品的让步接收套到不满足质量标准的设计成果，不因进度压力降低强制性要求。\n',
 'chapters/05-difficulty.md':'\n## 地层表述\n\n没有本项目实际勘察依据时，不断言沿线已有卵石层、软弱夹层或某类不良地质；可写遇粗颗粒地层、异常夹层时如何选测试手段与验证代表性的条件性安排。\n',
 'chapters/09-suggestions.md':'\n## 范围与比选\n\n保持合同建设规模、防洪功能和工作范围，不等于禁止合同范围内的堤线、断面、材料或基础处理方案优化。建议须明确适用条件与需履行的确认程序，不一概排除堤线走向、堤型优化后又在后节提出同类建议；避免自行缩减应开展的方案比选任务。\n'}
for rel,extra in additions.items():
    with (root/rel).open('a',encoding='utf-8') as f:f.write(extra)
with (root/'generation_brief.md').open('a',encoding='utf-8') as f:
    f.write('\n质量问题先修改、重新校审，合格后放行，不写不合格设计成果让步接收。无现场依据时，粗颗粒或软弱地层用遇到相应条件时的验证安排表述。建议保持合同规模与功能，允许本任务范围内的合理方案优化，不一面禁止所有堤线调整、一面又提出布置比选。响应流程直接写受理后确认处理节点，不交代为什么没有填写具体时限。\n')
s=skills.load_skill(root=target)
record={'version':s['version'],'root':str(target.resolve()),'content_hash':s['content_hash'],
    'parent_hash':parent['content_hash'],'files':s['files'],'adopted':False,'business_accepted':False}
(out/'candidate-1.5.44.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
print(s['version'],s['content_hash'])
