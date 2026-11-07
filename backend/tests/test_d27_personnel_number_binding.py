"""D27: exact adopted-roster tables bind the verified source before number checks.

Positive cases keep genuine certificate numbers / fact-backed years; negative
cases prove the binding does not relax changed values, extra unsourced columns,
missing people, renamed people, forged tables, or ordinary non-personnel tables.
"""
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services import chapter_generation as cg
from app.services.section_generation import (
    exact_resource_table_blocks,
    validate_business_tables_and_bases,
)

COLUMNS = ['岗位', '姓名', '职称', '专业', '证书名称', '级别', '证号']
ROLES = (['项目负责人', '设计负责人', '勘察负责人']
         + ['水文专业负责人', '水工专业负责人', '水保专业负责人', '环境专业负责人',
            '施工专业负责人', '造价专业负责人', '机电专业负责人']
         + ['技术人员1', '技术人员2', '技术人员3', '技术人员4', '技术人员5'])


def _roster():
    rows = [{
        '岗位': ROLES[i],
        '姓名': f'人员{i + 1}',
        '职称': '高级工程师',
        '专业': '水利水电工程',
        '证书名称': '职称证',
        '级别': '高级',
        '证号': f'2019{i + 1:06d}',
    } for i in range(15)]
    return rows


def _source_text(rows):
    lines = ['序号 | 本项目任职 | 姓名 | 职称 | 专业 | 执业或职业资格证明 | 备注',
             ' |  |  |  |  | 证书名称 | 级别 | 证号 | ']
    for index, row in enumerate(rows, 1):
        lines.append(' | '.join([str(index), row['岗位'], row['姓名'], row['职称'], row['专业'],
                                 row['证书名称'], row['级别'], row['证号'], '/']))
    return '\n'.join(lines)


def _resource(rows):
    return {'source_id': str(uuid4()), 'adoption_fact_id': str(uuid4()),
            'columns': list(COLUMNS), 'rows': [dict(row) for row in rows],
            'content_sha256': 'a' * 64, 'as_of': '2026-01-14'}


def _table_block(rows, extra_column=None):
    headers = list(COLUMNS)
    table_rows = [[row[col] for col in COLUMNS] for row in rows]
    if extra_column:
        headers.append(extra_column[0])
        table_rows = [row + [extra_column[1]] for row in table_rows]
    return {'id': 't1', 'type': 'table', 'headers': headers, 'rows': table_rows}


def _allowed(*texts):
    return {cg._normalize_number(n) for text in texts for n in cg._numbers_in(text)}


def _fact(value, fid=None):
    return SimpleNamespace(id=fid or str(uuid4()), key='historical_personnel_replay_adoption',
                           value=value, unit=None, conditions={}, claim_type='project_fact',
                           status='confirmed')


def _source(resource, text):
    return SimpleNamespace(id=resource['source_id'], text=text)


def test_exact_table_keeps_certificate_numbers_after_programmatic_binding():
    rows = _roster()
    resource = _resource(rows)
    text = _source_text(rows)
    block = _table_block(rows)
    adoption_fact = _fact('历史回放采用原正式方案15人名单')
    issues, questions = [], []

    # Without a claim the table numbers are unsourced: the old failure mode.
    unbound = cg._sanitize_numbers([dict(block)], [], [adoption_fact],
                                   [_source(resource, text)], _allowed(text), issues, questions)
    assert unbound['t1']['2019000001'] == 'unclaimed'

    block = _table_block(rows)
    claims = []
    bindings = cg._bind_adopted_table_sources(claims, [block], resource, text)
    assert bindings and all(item['block_id'] == 't1' for item in bindings)
    assert all(item['quote'] in cg._normalize_ws(cg._block_search_text(block)) for item in bindings)
    assert all(item['quote'] in cg._normalize_ws(text) for item in bindings)
    assert any(item['source_ids'] == [resource['source_id']] for item in claims)

    diagnostic = []
    redacted = cg._sanitize_numbers([block], claims, [adoption_fact],
                                    [_source(resource, text)], _allowed(text), issues, questions,
                                    diagnostic=diagnostic)
    assert redacted == {}
    assert block['rows'][0][-1] == rows[0]['证号']
    assert all(row[-1] == expected['证号'] for row, expected in zip(block['rows'], rows))
    assert diagnostic == []


def test_adopted_table_keeps_fact_backed_years_even_when_not_in_source():
    rows = _roster()
    resource = _resource(rows)
    text = _source_text(rows)
    block = _table_block(rows, extra_column=('从业年限', '18'))
    year_fact = _fact('18年', fid='year-fact')
    claims = [{'id': 'years', 'block_id': 't1', 'quote': '18', 'quote_type': 'verbatim',
               'claim_type': 'project_fact', 'source_ids': [], 'fact_refs': ['year-fact']}]
    cg._bind_adopted_table_sources(claims, [block], resource, text)

    redacted = cg._sanitize_numbers([block], claims, [year_fact], [_source(resource, text)],
                                    _allowed(text, '18年'), [], [])
    assert redacted == {}
    assert block['rows'][0][-1] == '18'
    assert block['rows'][12][-2] == rows[12]['证号']


def test_ordinary_non_personnel_table_is_unaffected():
    source = SimpleNamespace(id='s1', text='治理河长25.30km，另有说明。')
    block = {'id': 'b1', 'type': 'table', 'headers': ['项目', '数值'],
             'rows': [['治理河长', '25.30km'], ['自拟工期', '99天']]}
    claims = [{'id': 'c1', 'block_id': 'b1', 'quote': '25.30km', 'quote_type': 'verbatim',
               'claim_type': 'historical_reference', 'source_ids': ['s1'], 'fact_refs': []}]
    assert cg._bind_adopted_table_sources(claims, [block], None, source.text) == []
    issues = []
    redacted = cg._sanitize_numbers([block], claims, [], [source], _allowed(source.text), issues, [])
    assert '25.30' in block['rows'][0][1]
    assert '99' not in block['rows'][1][1]
    assert redacted['b1']['99'] == 'fabricated'


@pytest.mark.parametrize('change', ['cert', 'extra_unsourced_column'])
def test_changed_or_invented_number_is_not_bound_or_released(change):
    rows = _roster()
    resource = _resource(rows)
    text = _source_text(rows)
    guild = _fact('历史回放采用原正式方案15人名单')
    if change == 'cert':
        bad_rows = [dict(row) for row in rows]
        bad_rows[0]['证号'] = '20190198999'
        block = _table_block(bad_rows)
        with pytest.raises(ValueError):
            validate_business_tables_and_bases({'blocks': [block]}, {'resource_table': resource})
        assert exact_resource_table_blocks({'blocks': [block]}, resource) == []
        claims = [{'id': 'c1', 'block_id': 't1', 'quote': bad_rows[0]['证号'],
                   'quote_type': 'verbatim', 'claim_type': 'project_fact',
                   'source_ids': [], 'fact_refs': [guild.id]}]
        cg._bind_adopted_table_sources(claims, [block], resource, text)
        assert all(claim['source_ids'] == [] for claim in claims)
    else:
        block = _table_block(rows, extra_column=('从业年限', '22'))
        validate_business_tables_and_bases({'blocks': [block]}, {'resource_table': resource})
        assert exact_resource_table_blocks({'blocks': [block]}, resource) == [block]
        claims = []
        bindings = cg._bind_adopted_table_sources(claims, [block], resource, text)
        assert bindings
    issues = []
    diagnostic = []
    redacted = cg._sanitize_numbers([block], claims, [guild], [_source(resource, text)],
                                    _allowed(text), issues, [], diagnostic=diagnostic)
    if change == 'cert':
        assert '20190198999' not in str(block)
        assert redacted['t1']['20190198999'] == 'fabricated'
    else:
        assert '22' not in str(block)
        assert redacted['t1']['22'] == 'fabricated'
    assert diagnostic and diagnostic[0]['block_id'] == 't1'
    assert diagnostic[0]['block_text']
    assert 'cited_fact_numbers' in diagnostic[0] and 'cited_source_numbers' in diagnostic[0]


@pytest.mark.parametrize('change', ['missing_person', 'renamed_person'])
def test_missing_or_renamed_person_still_fails_grid_check(change):
    rows = _roster()
    resource = _resource(rows)
    bad = [dict(row) for row in rows]
    if change == 'missing_person':
        bad = bad[:-1]
    else:
        bad[3]['姓名'] = '更换姓名'
    with pytest.raises(ValueError):
        validate_business_tables_and_bases({'blocks': [_table_block(bad)]},
                                           {'resource_table': resource})


def test_forged_or_unverified_adoption_table_never_receives_binding():
    rows = _roster()
    text = _source_text(rows)
    block = _table_block(rows)
    adoption_fact = _fact('历史回放采用原正式方案15人名单')
    claims = [{'id': 'c1', 'block_id': 't1', 'quote': '人员1',
               'quote_type': 'verbatim', 'claim_type': 'project_fact',
               'source_ids': [], 'fact_refs': [adoption_fact.id]}]
    # No verified resource => no binding, even if the table happens to look exact.
    assert cg._bind_adopted_table_sources(claims, [block], None, text) == []
    assert claims[0]['source_ids'] == []
    redacted = cg._sanitize_numbers([block], claims, [adoption_fact], [_source(_resource(rows), text)],
                                    _allowed(text), [], [])
    # Numbers come from a source block that the claim does not cite: still blocked.
    assert redacted and redacted['t1']['2019000001'] == 'unsupported'
