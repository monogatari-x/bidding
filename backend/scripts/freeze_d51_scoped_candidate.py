"""Freeze 1.5.52: prevent four-chapter task guidance leaking into overview/personnel."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
out=Path('var/quality/s2-implementation-2026-10-29')
parent=skills.load_skill(root=out/'candidate-1.5.51')
assert parent['content_hash']=='f2465e0652103e980fbafc7f8eae34058393f55a7b54f77df9b0f90ab393379c'
target=out/'candidate-1.5.52';assert not target.exists()
shutil.copytree(parent['root'],target/'water_design_v1');root=target/'water_design_v1'
p=root/'manifest.yaml';m=yaml.safe_load(p.read_text('utf-8'))
m.update(version='1.5.52',updated_at='2026-11-05',
    generation_brief_chapters=['measures','difficulty','suggestions','followup'],
    description='Candidate: scope the verified task-writing brief to its four validated chapter types',
    description_notes='D51 scope review: chapter guidance and brief content unchanged from 1.5.51; task-focused brief and its optional revision checks now apply only to measures/difficulty/suggestions/followup. Overview and personnel retain their own writing instructions. Experimental semantic automatic rewriting remains disabled. Not adopted.')
p.write_text(yaml.safe_dump(m,allow_unicode=True,sort_keys=False),'utf-8')
s=skills.load_skill(root=target)
for key in m['generation_brief_chapters']:
    assert s['chapters'][key]['content']==parent['chapters'][key]['content']
assert s['generation_brief']==parent['generation_brief'] and s['system']==parent['system']
record={'version':s['version'],'root':str(target.resolve()),'content_hash':s['content_hash'],
    'parent_hash':parent['content_hash'],'files':s['files'],'adopted':False,'business_accepted':False,
    'scope_only_change':True,'validated_four_chapter_content_identical_to':'1.5.51'}
(out/'candidate-1.5.52.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
print(s['version'],s['content_hash'])
