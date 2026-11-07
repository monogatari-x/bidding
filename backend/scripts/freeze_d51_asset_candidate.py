"""Freeze 1.5.45: close style leaks in diagram explanations and response paragraphs."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
out=Path('var/quality/s2-implementation-2026-10-29'); parent=skills.load_skill(root=out/'candidate-1.5.44')
assert parent['content_hash']=='307cd70c04499c512c2696d44f341ba3e288d891abdf6becff978060160c8a48'
target=out/'candidate-1.5.45'; assert not target.exists()
shutil.copytree(parent['root'],target/'water_design_v1'); root=target/'water_design_v1'
p=root/'manifest.yaml'; manifest=yaml.safe_load(p.read_text('utf-8'))
manifest.update(version='1.5.45',description='Candidate: direct service prose and positive applicability descriptions for typed diagrams',
    description_notes='D51: 1.5.44 improved professional content but diagram applicability still copied internal disclaimers; extend the same model-only style review to authored asset text without changing frozen asset templates or graph structure. Not adopted.')
manifest['generation_review_phrases']+=['不表示本工程已发生','合同未明确约定时']
p.write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),'utf-8')
with (root/'generation_brief.md').open('a',encoding='utf-8') as f:
    f.write('\n流程图的applicability只写它用于哪类服务或管理事项、由谁执行及输入输出，不写“不表示本工程已发生变更”等自证句。响应段落直接写受理后确认回复节点、调度专业人员与跟踪答复，不再介绍“合同未明确约定时”这一编写前提。\n')
s=skills.load_skill(root=target)
record={'version':s['version'],'root':str(target.resolve()),'content_hash':s['content_hash'],
    'parent_hash':parent['content_hash'],'files':s['files'],'adopted':False,'business_accepted':False}
(out/'candidate-1.5.45.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
print(s['version'],s['content_hash'])
