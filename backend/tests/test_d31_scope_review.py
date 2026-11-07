import pytest
from app.services.scope_lock import detect_scope_inflation


@pytest.mark.parametrize('text',[
    '某县发展改革局以某发改〔2022〕50号批复某河流治理工程可行性研究报告，工程已获批准。',
    '某河整治工程已由某县发展改革局批复可行性研究报告，作为区域建设背景。',
])
def test_existing_approval_is_not_a_new_purchased_stage(text):
    assert not detect_scope_inflation([{'id':'p','type':'paragraph','text':text}],[],project_stage='实施阶段')


@pytest.mark.parametrize('text',[
    '我单位将编制可行性研究报告。',
    '某河工程已由发展改革局批复可行性研究报告，我单位拟承接可行性研究报告修编。',
    '本合同新增可行性研究报告编制。',
])
def test_approval_context_does_not_hide_a_new_compilation_promise(text):
    assert detect_scope_inflation([{'id':'p','type':'paragraph','text':text}],[],project_stage='实施阶段')
