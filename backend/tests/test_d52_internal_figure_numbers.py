"""Figure/table labels are editorial identifiers, not sourced engineering values."""
import pytest
from app.services import chapter_generation as cg


@pytest.mark.parametrize('text,expected', [
    ('岗位关系见表1。', []),
    ('表1 勘察设计机构岗位关系', []),
    ('流程如图2所示，堤长25.30km。', ['25.30']),
    ('见表1-2，工程数量88台。', ['88']),
    ('图2—3 控制流程，服务期限30日。', ['30']),
    ('表1.5m高的构件。', ['1.5']),
    ('仪表1m高。', ['1']),
    ('表12万元，图3米。', ['12', '3']),
    ('比例尺图1:500。', ['1', '500']),
    ('配备仪表12个、测图3幅。', ['12', '3']),
])
def test_editorial_labels_do_not_prove_or_hide_engineering_numbers(text, expected):
    assert cg._numbers_in(text) == expected


def test_real_unsourced_number_is_still_blocked_next_to_an_internal_reference():
    block = {'id': 'b1', 'type': 'paragraph', 'text': '组织关系见表1，拟投入88台钻机。'}
    issues = []; questions = []
    redacted = cg._sanitize_numbers([block], [], [], [], set(), issues, questions)
    assert redacted['b1'] == {'88': 'fabricated'}
    assert any(i['code'] == 'FABRICATED_NUMBER' for i in issues)


def test_internal_label_only_keeps_exact_business_text_without_fact_fabrication():
    block = {'id': 'b1', 'type': 'paragraph', 'text': '组织关系见表1，各专业负责人组织提资。'}
    before = dict(block)
    assert cg._sanitize_numbers([block], [], [], [], set(), [], []) == {}
    assert block == before


@pytest.mark.parametrize('text,issue', [
    ('表1 设计洪水计算与断面复核职责', False),
    ('表1 设计洪水100m³/s与断面复核', True),
])
def test_skill_numeric_hint_uses_same_label_boundary(text, issue):
    from app.services import skills
    skill = {'rules': [{'type': 'numeric_term_without_evidence', 'code': 'probe', 'terms': ['设计洪水'], 'message': '需依据'}]}
    result = skills.review_generated_content(skill, [{'id': 'b', 'type': 'paragraph', 'text': text}], [])
    assert bool(result) is issue
