from types import SimpleNamespace
from app.services import chapter_generation as cg


def test_actual_generation_prompt_labels_sources_before_the_model_call():
    project=SimpleNamespace(name='测试河流项目',engineering_type='river',service_stage='实施阶段')
    chapter=SimpleNamespace(title='工程概况',objective='',target_length=3000)
    sources=[SimpleNamespace(id='historical',page_no=1,text='既有调查记载岸坡冲刷。'),
             SimpleNamespace(id='government',page_no=1,text='政府统计原文。')]
    _,prompt=cg._build_chapter_prompt(project,chapter,[],[],sources,{'historical':'授权参考：本项目方案','government':'公开检索：县情'},[],None)
    assert 'historical_reference，source_ids填本行ID' in prompt
    assert 'regional_background，source_ids填本行ID' in prompt
    assert '既有调查记载岸坡冲刷' in prompt
