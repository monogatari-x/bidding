import shutil
import pytest
import yaml
from app.services import skills


@pytest.mark.parametrize('title,enabled',[
    ('工程概况',False),('拟投入的勘察设计人员',False),
    ('勘察设计质量、进度、保密等保证措施',True),('勘察设计工作重点、难点分析',True),
    ('对本工程勘察设计的合理化建议',True),('后续服务组织与响应安排',True),
])
def test_four_chapter_brief_does_not_turn_overview_or_roster_into_work_plan(title,enabled):
    original={**skills.load_skill(),'generation_brief':'ONLY_FOR_FOUR_CHAPTERS',
        'generation_review_phrases':['专用检查'],'generation_evidence_review':True,
        'generation_brief_chapters':['measures','difficulty','suggestions','followup']}
    effective=skills.generation_for_chapter(original,title)
    fragment=skills.build_prompt_fragment(original,title)
    assert ('ONLY_FOR_FOUR_CHAPTERS' in fragment) is enabled
    assert bool(effective['generation_brief']) is enabled
    assert bool(effective['generation_review_phrases']) is enabled
    assert effective['generation_evidence_review'] is enabled
    assert effective['content_hash']==original['content_hash']
    assert original['generation_brief']=='ONLY_FOR_FOUR_CHAPTERS'


@pytest.mark.parametrize('scope',[[],['missing'],['measures','measures']])
def test_invalid_brief_scope_is_rejected(tmp_path,scope):
    package=tmp_path/'skills/water_design_v1'
    shutil.copytree(skills.load_skill()['root'],package,ignore=shutil.ignore_patterns('versions'))
    p=package/'manifest.yaml';m=yaml.safe_load(p.read_text('utf-8'))
    m.update(generation_brief_file='generation_brief.md',generation_brief_chapters=scope)
    (package/'generation_brief.md').write_text('指定章节成稿要求','utf-8')
    p.write_text(yaml.safe_dump(m,allow_unicode=True),'utf-8')
    with pytest.raises(skills.SkillError,match='适用章节'):
        skills.load_skill(root=package.parent)
