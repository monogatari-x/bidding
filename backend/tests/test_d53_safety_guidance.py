"""Safety guidance must be explicit, scoped, versioned, and available before writing."""
from pathlib import Path
from types import SimpleNamespace as S
import shutil
import pytest
import yaml
from app.services import skills, section_generation as sg, chapter_plan


@pytest.fixture
def package(tmp_path):
    source = skills.load_skill()
    root = tmp_path / 'skills'
    shutil.copytree(source['root'], root / 'water_design_v1', ignore=shutil.ignore_patterns('versions'))
    target = root / 'water_design_v1'
    manifest = yaml.safe_load((target / 'manifest.yaml').read_text('utf-8'))
    manifest['chapters'] = [c for c in manifest['chapters'] if c['key'] != 'safety']
    manifest['chapters'].append({'key': 'safety', 'title': '勘察设计安全保证措施', 'file': 'chapters/11-safety.md',
        'keywords': ['勘察设计安全保证', '安全保证措施'], 'outline_policy': 'refine_only'})
    manifest['generation_brief_chapters'] = list(dict.fromkeys(manifest['generation_brief_chapters'] + ['safety']))
    (target / 'manifest.yaml').write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), 'utf-8')
    (target / 'chapters/11-safety.md').write_text('# 安全\n## 推荐二级结构\n\n1. 临水作业安全\n2. 应急撤离\n3. 设计成果安全\n', 'utf-8')
    (target / 'safety_sections.yaml').unlink(missing_ok=True)
    return root, target


def test_safety_profile_opt_in_by_guidance_and_file(package):
    root, target = package
    chapter = S(title='勘察设计安全保证措施', section_key='content:8')
    project = S(engineering_type='river')
    loaded = skills.load_skill(root=root)
    assert skills.select_chapter_guidance(chapter.title, skill=loaded, section_key=chapter.section_key)['key'] == 'safety'
    assert sg.professional_sections(loaded, project, chapter) is None
    (target / 'safety_sections.yaml').write_text('- title: 临水作业安全\n  point: 风险、措施、停作和监护\n', 'utf-8')
    changed = skills.load_skill(root=root)
    assert changed['content_hash'] != loaded['content_hash']
    assert sg.professional_sections(changed, project, chapter)[0]['title'] == '临水作业安全'
    assert sg.professional_sections(changed, project, S(title='拟投入的勘察设计人员', section_key='content:6')) is None
    assert sg.professional_sections(changed, project, S(title='后续服务人员安排', section_key='content:11')) is None
    # Tender ordinals cannot override the chapter's actual purpose.
    assert sg.professional_sections(changed, project, S(title='勘察设计安全保证措施', section_key='scoring:1')) == [{'title': '临水作业安全', 'point': '风险、措施、停作和监护'}]


@pytest.mark.parametrize('invalid', ['{}', '[]', '- title: 安全\n', '- point: 只有要点\n', '- bad\n'])
def test_invalid_safety_profile_fails_explicitly(package, invalid):
    root, target = package
    (target / 'safety_sections.yaml').write_text(invalid, 'utf-8')
    with pytest.raises(ValueError, match='安全措施'):
        sg.professional_sections(skills.load_skill(root=root), S(engineering_type='river'), S(title='勘察设计安全保证措施', section_key='content:8'))


def test_safety_upfront_brief_does_not_leak_to_overview_or_personnel(package):
    root, _ = package
    loaded = skills.load_skill(root=root)
    assert loaded['generation_brief'].strip() in skills.build_prompt_fragment(loaded, '勘察设计安全保证措施')
    for title in ('工程概况', '拟投入的勘察设计人员'):
        assert skills.generation_for_chapter(loaded, title)['generation_brief'] == ''
    # Reordering scoring items never changes the semantic card or leaks a brief.
    for index in range(1, 6):
        key = f'scoring:{index}'
        assert skills.select_chapter_guidance('勘察设计安全保证措施', skill=loaded, section_key=key)['key'] == 'safety'
        for title in ('工程概况', '拟投入的勘察设计人员'):
            assert skills.generation_for_chapter(loaded, title, section_key=key)['generation_brief'] == ''


@pytest.mark.parametrize('title', ['测量踏勘与临水岸坡作业安全', '勘察设计成果的安全控制', '安全责任与人员交底'])
def test_safety_plan_does_not_use_survey_design_or_cv_template(title):
    point = chapter_plan._section_point(title, S(title='勘察设计安全保证措施'))
    assert '停作撤离' in point and '实名人员简历' in point
    assert '坐标/高程系统' not in point and '总体布置与方案比选' not in point
