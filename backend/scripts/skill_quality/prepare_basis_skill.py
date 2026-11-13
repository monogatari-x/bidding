"""Create an isolated 1.6.3 candidate from the exact deployed 1.6.2 package."""
from pathlib import Path
import json, shutil, sys
import yaml

BASE = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BASE/'backend'))
from app.services import skills

previous = json.loads((BASE/'workbench/data/skill-fix-service-deliverables-20261111/current-release.json').read_text('utf-8'))
source = skills.load_skill(root=Path(previous['path'])/'payload/skills')
assert source['version']=='1.6.2' and source['content_hash']=='b5f4a8c61be3c73981c6cb8cb2d62052d6b8c7ddbe3427020c326cb4d802405b'
root = BASE/'backend/skill_candidates/20261112-basis-goals-v163/water_design_v1'
root.mkdir(parents=True,exist_ok=True)
for rel in source['files']:
    p=root/rel;p.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source['root']/rel,p)
manifest=yaml.safe_load((root/'manifest.yaml').read_text('utf-8'))
manifest.update(version='1.6.3',status='candidate',updated_at='2026-11-12',release_base_version='1.6.2',
                description='补齐勘察设计依据与工作目标指引，覆盖色达项目全部现有一级正文')
for key in ('release_name','release_date','source_candidate_hash','release_notes'):manifest.pop(key,None)
manifest['chapters'].append({'key':'basis_goals','title':'勘察设计依据与工作目标',
    'file':'chapters/22-basis-goals.md','exact_titles':['勘察设计依据、勘察设计工作目标','勘察设计依据与工作目标',
        '勘察设计依据及工作目标','设计依据与工作目标','设计依据与目标','勘察设计依据','勘察设计工作目标'],
    'keywords':['勘察设计依据','设计依据与目标','勘察设计工作目标'],
    'outline_policy':'refine_only','recommended_length':1600})
for key in ('generation_brief_chapters','quality_review_chapters'):
    manifest[key].append('basis_goals')
(root/'manifest.yaml').write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False,width=100),'utf-8')
print(str(root))
