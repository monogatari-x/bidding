from types import SimpleNamespace
from pathlib import Path
from uuid import uuid4
import hashlib
import json

import pytest
from fastapi import HTTPException

from app import llm
from app.services import chapter_generation as cg, document_policy, skills, proposal_quality, professional_checks

CANDIDATE = Path(__file__).resolve().parents[1] / 'skill_candidates/20261111-proposal-v161'
TECHNICAL = [
    ('项目总体方案', 'overall'), ('质量安全保障方案', 'quality_safety'),
    ('进度保障方案', 'schedule'), ('团队人员配置', 'personnel'), ('履约能力', 'capability'),
]
FORMS = ['法定代表人授权书', '法定代表人/单位负责人身份证明书', '承诺函', '联合体协议书',
         '供应商和报价产品其他资格、资质性及其他类似效力要求的相关证明材料',
         '报价函', '报价一览表', '商务应答表', '供应商基本情况表', '类似项目业绩一览表']


@pytest.mark.parametrize('title,key', TECHNICAL)
def test_all_business_chapters_match_regardless_of_tender_number(title, key):
    skill = skills.load_skill(root=CANDIDATE)
    for section in ('content:1', 'scoring:4', 'scoring:5', 'format:7', None):
        assert skills.select_chapter_guidance(title, skill=skill, section_key=section)['key'] == key
        scoped = skills.generation_for_chapter(skill, title, section_key=section)
        assert scoped['generation_brief']
        assert '【本章专业指引：' in skills.build_prompt_fragment(skill, title, section_key=section)
    assert document_policy.kind(title) != 'form'


def test_unknown_scoring_number_never_selects_an_unrelated_card():
    skill = skills.load_skill(root=CANDIDATE)
    assert skills.select_chapter_guidance('一个未识别用途', skill=skill, section_key='scoring:5') is None
    assert document_policy.kind('勘察设计质量、进度、保密等保证措施', 'format:4') == 'narrative'


@pytest.mark.parametrize('title', FORMS)
def test_form_cannot_call_prose_generator_or_write_revision(title, monkeypatch):
    # Only the initial read of the owning project is allowed before rejection.
    class DB:
        calls = 0
        def query(self, model):
            self.calls += 1
            assert self.calls == 1
            return SimpleNamespace(filter=lambda *a: SimpleNamespace(first=lambda: SimpleNamespace(id=uuid4())))
    def forbidden(*a, **kw):
        pytest.fail('A form must not call a model')
    monkeypatch.setattr(cg, 'AnthropicCompatClient', forbidden)
    chapter = SimpleNamespace(id=uuid4(), project_id=uuid4(), title=title, section_key='format:1')
    with pytest.raises(HTTPException) as caught:
        cg.generate_chapter(DB(), SimpleNamespace(), chapter)
    assert caught.value.detail['code'] == 'FORM_TEMPLATE_REQUIRED'
    outline = document_policy.apply_to_outline([{'title': title, 'level': 1, 'section_key': 'format:1'}])
    assert outline[0]['target_length'] == 0


def test_length_follows_purpose_and_evidence_is_not_padded():
    assert document_policy.default_target('项目总体方案') > document_policy.default_target('团队人员配置')
    assert document_policy.length_bounds(SimpleNamespace(title='履约能力', target_length=3200))[0] == 0


def test_overall_section_profile_covers_disciplines_inside_scoring_structure():
    from app.services.section_generation import professional_sections
    skill = skills.load_skill(root=CANDIDATE)
    sections = professional_sections(skill, SimpleNamespace(engineering_type='river'),
                                     SimpleNamespace(title='项目总体方案', section_key='content:1'))
    assert [s['title'] for s in sections] == ['项目区域现状分析', '勘察设计思路和原则', '项目重难点分析及应对措施', '后续服务内容']
    assert len(sections[1]['subtopics']) == 6
    assert skill['method_topics']['河道水力分析与水面线工作方案'] in sections[1]['guide']


def test_quality_model_mismatch_is_rejected_without_fallback(monkeypatch):
    client = llm.quality_client(lambda: llm.AnthropicCompatClient(base_url='https://example.invalid', api_key='test', provider='openai'))
    monkeypatch.setattr(client, '_post_openai', lambda *a: {'model': 'deepseek-flash', 'choices': [{'message': {'content': 'wrong tier'}}]})
    with pytest.raises(llm.LLMError) as caught:
        client.chat('', [{'role': 'user', 'content': 'test'}])
    assert caught.value.code == 'LLM_MODEL_MISMATCH'


def test_requested_and_actual_model_are_retained(monkeypatch):
    client = llm.AnthropicCompatClient(base_url='https://example.invalid', api_key='test', model='legacy-alias', provider='openai')
    monkeypatch.setattr(client, '_post_openai', lambda *a: {'model': 'actual-model', 'choices': [{'message': {'content': '{"ok":true}'}}]})
    result, usage = cg._call_json(client, '', 'test', lambda data: None)
    assert result['ok']
    assert usage['requested_model'] == 'legacy-alias' and usage['model'] == 'actual-model'


def test_deepseek_thinking_switch_is_sent_without_leaking_extension_to_other_providers(monkeypatch):
    payloads = []
    def response(payload):
        payloads.append(payload)
        return {'model': 'test', 'choices': [{'message': {'content': 'OK'}}]}
    client = llm.AnthropicCompatClient(base_url='https://api.deepseek.com', api_key='test', model='test', provider='openai')
    monkeypatch.setattr(client, '_post_openai', response)
    client.chat('', [], thinking=False)
    client.chat('', [], thinking=True)
    client.base_url = 'https://example.invalid'
    client.chat('', [])
    assert payloads[0]['thinking']['type'] == 'disabled'
    assert payloads[1]['thinking']['type'] == 'enabled'
    assert 'thinking' not in payloads[2]


def test_review_rejects_invented_quote_and_cannot_approve(monkeypatch):
    blocks = [{'id': 'b1', 'type': 'paragraph', 'text': '现场调查尚需安排，不能证明病害分布。'}]
    def call(client, system, prompt, validate, **kw):
        finding = {'quote_id': 'nonexistent', 'severity': 'major', 'dimension': '事实', 'reason': '缺乏来源'}
        with pytest.raises(ValueError): validate({'findings': [finding]})
        with pytest.raises(ValueError): validate({'findings': [], 'approved': True})
        finding['quote_id'] = 'b1:q0'
        validate({'findings': [finding]})
        return {'findings': [finding]}, {}
    monkeypatch.setattr(cg, '_call_json', call)
    result, _ = proposal_quality.audit(None, SimpleNamespace(title='方案'), blocks, [], [], [], skill={'quality_review': '审读标准'})
    issues = proposal_quality.issues_from_findings(result)
    assert issues[0]['severity'] == 'blocker'
    assert issues[0]['detail']['automatic_approval'] is False
    assert issues[0]['detail']['quote'] == blocks[0]['text']


def test_standard_code_presence_cannot_replace_verified_basis():
    skill = skills.load_skill(root=CANDIDATE)
    chapter = SimpleNamespace(title='项目总体方案', section_key='content:1')
    blocks = [{'id': 'b1', 'type': 'paragraph', 'text': '按GB 50286-2013开展相关工作。'}]
    missing = professional_checks.standards_issues(chapter, blocks, [], [], skill=skill, as_of='2026-11-11')
    assert missing[0]['code'] == 'STANDARD_BASIS_UNAVAILABLE'
    text = json.dumps({'schema': 'verified-standard-metadata/v1', 'as_of': '2026-11-11', 'standards': [
        {'name': '测试标准', 'code': 'GB 50286-2013', 'effective_from': '2013-05-01', 'source_url': 'https://example.invalid/standard'}]})
    source = SimpleNamespace(id='source', text=text, content_sha256=hashlib.sha256(text.encode()).hexdigest())
    uncited = professional_checks.standards_issues(chapter, blocks, [], [source], skill=skill, as_of='2026-11-11')
    assert any(i['code'] == 'STANDARD_CITATION_UNVERIFIED' for i in uncited)
    cited = professional_checks.standards_issues(chapter, blocks, [{'block_id': 'b1', 'source_ids': ['source']}], [source], skill=skill, as_of='2026-11-11')
    assert not cited  # validates linkage only; professional applicability remains for independent review
    source.content_sha256 = 'changed'
    invalid = professional_checks.standards_issues(chapter, blocks, [], [source], skill=skill, as_of='2026-11-11')
    assert invalid[0]['code'] == 'STANDARD_BASIS_UNAVAILABLE'
