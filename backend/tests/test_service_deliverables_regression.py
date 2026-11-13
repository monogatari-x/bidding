from pathlib import Path
from types import SimpleNamespace as S

import pytest

from app.services import skills, tender_structure as ts, outline_plan as op, document_policy

ROOT = Path(__file__).resolve().parents[1] / 'skill_candidates/20261111-service-deliverables-v162'


@pytest.mark.parametrize('title,key,length', [('服务内容', 'service_scope', 1200), ('成果要求', 'deliverables', 1000), ('安全责任要求', 'safety', 1500)])
def test_current_regenerated_titles_have_real_cards_and_suitable_lengths(title, key, length):
    skill = skills.load_skill(root=ROOT)
    for section in ['content:1', 'content:2', 'format:11', 'scoring:4']:
        guide = skills.select_chapter_guidance(title, skill=skill, section_key=section)
        assert guide['key'] == key and guide['recommended_length'] == length
        fragment = skills.build_prompt_fragment(skill, title, section_key=section)
        assert guide['content'] in fragment and '【成稿要求】' in fragment
    assert document_policy.effective_target(S(title=title, target_length=3200), length) == length
    assert document_policy.effective_target(S(title=title, target_length=2500), length) == 2500


def test_real_service_clauses_are_not_evidence_of_scheme_or_format_outline():
    pages = [ts._Page(page_no=7, text='第六章 采购要求\n（一）服务内容\n完成本项目勘察设计服务。\n3、成果要求：提交勘察、初步设计及施工图成果。\n4、安全责任要求：注意自身安全。', printed_page=None)]
    warnings = []
    assert ts._ground_llm_items([{'title': '服务内容', 'quote': '服务内容'}, {'title': '成果要求', 'quote': '成果要求'}], pages, warnings, '方案内容清单') == []
    assert ts._ground_llm_items([{'title': '安全责任要求', 'quote': '安全责任要求'}], pages, warnings, '格式章节') == []
    assert len(warnings) == 3


def test_actual_two_item_scheme_list_remains_supported():
    pages = [ts._Page(page_no=12, text='第八章 投标文件格式\n方案编制内容：1、工程概况；2、工作范围。', printed_page=None)]
    result = ts._ground_llm_items([{'title': '工程概况', 'quote': '1、工程概况'}, {'title': '工作范围', 'quote': '2、工作范围'}], pages, [], '方案内容清单')
    assert [r['title'] for r in result] == ['工程概况', '工作范围']


def test_repeated_form_title_locates_actual_format_occurrence_and_rejects_synthesized_heading():
    pages = [ts._Page(page_no=7, text='第六章 服务要求\n需提供承诺函。', printed_page=None),
             ts._Page(page_no=11, text='第八章 响文件格式\n三、承诺函\n按原模板填写。\n第九章 合同', printed_page=None)]
    warnings = []
    result = ts._ground_llm_items([{'title': '承诺函', 'quote': '承诺函'}, {'title': '安全责任要求', 'quote': '按原模板填写'}], pages, warnings, '格式章节')
    assert len(result) == 1 and result[0]['source_page'] == 11
    assert warnings
    assert document_policy.kind('保密承诺') == 'form'
    assert document_policy.kind('保密保证措施') == 'narrative'


def test_full_current_18_item_outline_has_no_unresolved_business_chapter():
    skill = skills.load_skill(root=ROOT)
    titles = ['服务内容', '成果要求', '项目总体方案', '质量安全保障方案', '进度保障方案', '团队人员配置', '履约能力',
              '法定代表人授权书', '法定代表人/单位负责人身份证明书', '承诺函', '联合体协议书', '报价函', '报价一览表',
              '商务应答表', '供应商基本情况表', '类似项目业绩一览表', '保密承诺', '安全责任要求']
    planned = document_policy.apply_to_outline([{'title': title, 'level': 1, 'section_key': f'content:{i}', 'target_length': 3200} for i, title in enumerate(titles)])
    assert op.preflight_skill_bindings(planned, skill) == []
    assert sum(document_policy.kind(c['title']) == 'form' for c in planned) == 10
    assert planned[0]['target_length'] == 1200 and planned[1]['target_length'] == 1000


def test_procurement_scoring_without_224_keeps_scored_children_and_personnel():
    page = ts._Page(10, '''第七章 评审标准
2 | 项目勘察设计技术方案56% | 56分 | 1、供应商提供的项目总体方案。包括现状与技术思路，符合要求得24分。
2、供应商提供的质量安全保障方案。内容完整得24分。3、供应商提供的进度保障方案。内容完整得8分。
3 | 团队人员配置26% | 26分 | 对应人员条件。
4 | 履约能力8% | 8分 | 对应履约证明。
第八章 响文件格式''', None)
    text, page_of, printed = ts._compact([page])
    result = ts._extract_scoring_sections(text, page_of, printed)
    assert [r['title'] for r in result] == ['项目总体方案', '质量安全保障方案', '进度保障方案', '团队人员配置', '履约能力']


def test_multipart_forms_ignore_toc_and_contract_references_keep_unumbered_identity():
    page = ts._Page(11, '''目录
第八章 响文件格式 37
第九章 合同 58
第八章 响文件格式
第一部分 “资格性响应文件”格式
一、法定代表人授权书
法定代表人/单位负责人身份证明书
二、承诺函
按磋商文件第三章要求承诺。
第二部分 “其他响应性文件”格式
日期： 年 月 日 一、报价函
二、技术应答表
三、供应商本项目管理、技术、服务人员情况表
四、项目服务方案（格式自拟）
合同
一、非本次格式的承诺函
''', None)
    text, page_of, printed = ts._compact([page])
    forms = ts._extract_multipart_response_formats({11: page.text}, page_of, printed)
    assert [r['title'] for r in forms] == ['法定代表人授权书', '法定代表人/单位负责人身份证明书', '承诺函', '报价函', '技术应答表', '供应商本项目管理、技术、服务人员情况表', '项目服务方案（格式自拟）']


def test_strict_skill_supplies_score_suboutline_and_format_container_is_not_duplicate_chapter():
    skill = skills.load_skill(root=ROOT)
    structure = {'scheme_contents': [], 'scoring_sections': [{'key': 'scoring:1', 'order': 1, 'title': '质量安全保障方案'}],
                 'format_sections': [
                     {'key': 'format:1', 'number': 1, 'numeral': '一', 'title': '承诺函'},
                     {'key': 'format:2', 'number': 2, 'numeral': '二', 'title': '承诺函'},
                     {'key': 'format:3', 'number': 3, 'numeral': '三', 'title': '供应商诚信情况承诺函'},
                     {'key': 'format:4', 'number': 4, 'numeral': '四', 'title': '项目服务方案（格式自拟）'}]}
    planned, _ = op._build_tender_outline(S(name='采购项目', engineering_type='river', service_stage='设计'), [], structure, skill=skill)
    assert all(c['level'] == 1 for c in planned)
    assert [c['title'] for c in planned] == ['质量安全保障方案', '承诺函', '供应商诚信情况承诺函']
    assert 'format:4' in planned[0]['section_key']
    assert set(planned[1]['section_key'].split(',')) == {'format:1', 'format:2'}


def test_unsupported_generated_title_is_rejected_before_archiving_existing_outline(as_alice, monkeypatch):
    from tests.test_d8_chapters import _req
    project = as_alice.post('/api/v1/projects', json={'name': '目录指引预检', 'engineering_type': 'river', 'service_stage': '勘察设计'}).json()['id']
    _req(project, '本项目应提交勘察设计服务方案。')
    monkeypatch.setattr(skills, 'SKILLS_DIR', ROOT)
    monkeypatch.setattr(op.tender_structure, 'extract_tender_structure', lambda *a, **kw: {
        'scheme_contents': [{'key': f'content:{i}', 'title': title} for i, title in enumerate(['服务内容', '成果要求', '无法识别的章节'], 1)],
        'scoring_sections': [], 'format_sections': [], 'warnings': [], 'document': None})
    def must_not_archive(*a, **kw):
        pytest.fail('Unsupported outline must be rejected before replacing the current one')
    monkeypatch.setattr(op, '_archive_existing_chapters', must_not_archive)
    response = as_alice.post(f'/api/v1/projects/{project}/outline:generate', json={})
    assert response.status_code == 422
    assert response.json()['code'] == 'OUTLINE_GUIDANCE_UNRESOLVED'
    assert response.json()['details']['chapters'][0]['title'] == '无法识别的章节'
