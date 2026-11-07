import pytest
from app.services.section_generation import validate_business_tables_and_bases


def _check(text):
    resource = {'columns': ['岗位', '姓名'], 'rows': [{'岗位': '项目负责人', '姓名': '甲'}, {'岗位': '水工专业负责人', '姓名': '乙'}, {'岗位': '技术人员1', '姓名': '丙'}]}
    data = {'blocks': [{'type': 'table', 'headers': ['岗位', '姓名'], 'rows': [['项目负责人', '甲'], ['水工专业负责人', '乙'], ['技术人员1', '丙']]}, {'type': 'paragraph', 'text': text}]}
    validate_business_tables_and_bases(data, {'resource_table': resource})


def test_exact_table_does_not_hide_incorrect_layer_totals():
    with pytest.raises(ValueError, match='分层计数合计4人'):
        _check('项目负责人1人，负责协调；专业负责人2人，负责各专业；技术人员1人，负责辅助作业。')


def test_correct_layer_totals_pass():
    _check('项目负责人1人，专业负责人1人，技术人员1人。')


def test_specific_professional_count_is_not_compared_to_all_professionals():
    _check('水工专业负责人1人，项目负责人1人，技术人员1人。')
