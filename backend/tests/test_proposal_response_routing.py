"""Regression against the actual audited tender, not title-only guide hits."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace as S
from uuid import UUID
import json

import pytest
from app.services import skills, proposal_requirements as pr, proposed_schedule as ps
from app.services import outline_plan as op, chapter_generation as cg, style_lint

ROOT = Path(__file__).resolve().parents[1]/'skill_candidates/20261112-response-v165'
AUDIT = Path(__file__).parent/'fixtures/proposal-response-tender.json'


@pytest.fixture
def audited():
    data = json.loads(AUDIT.read_text('utf-8'))
    return data, [S(**r) for r in data['requirements']], [S(**s) for s in data['sources']]


def test_real_five_chapters_receive_their_score_and_contract_requirements(audited):
    data, requirements, _ = audited
    skill = skills.load_skill(root=ROOT)
    titles = [c['chapter']['title'] for c in data['chapters'][:5]]
    actual = {title: pr.select(title, requirements, skill=skill) for title in titles}
    assert len({tuple(r.id for r in rows) for rows in actual.values()}) == 5
    for title in titles[:3]:
        assert any(r.category == 'scoring' and title in r.quote for r in actual[title])
    assert any('24小时' in r.quote for r in actual[titles[0]])
    assert any('顺延' in r.quote for r in actual[titles[2]])
    assert all(any(r.id == expected for r in actual['团队人员配置']) for expected in
               ['c20bfc39-d1e6-45a8-8499-f2281feb275f', '52a84d06-559e-4acc-accc-28608a2bd695', '8dd3032f-0354-40ac-b752-01ee0653ed24'])
    assert any('2023年1月1日' in r.quote for r in actual['履约能力'])
    assert not any('磋商日期' in r.quote or '付款条件' in r.quote for rows in actual.values() for r in rows)
    structure = {'scheme_contents': [], 'format_sections': [], 'scoring_sections': [
        {'key': f'scoring:{i}', 'order': i, 'title': t} for i, t in enumerate(titles, 1)]}
    planned, _ = op._build_tender_outline(S(engineering_type='river'), requirements, structure, skill=skill)
    assert len(planned) == 5
    assert {c['title']: set(c['requirement_revision_ids']) for c in planned} == {
        t: {r.id for r in rows} for t, rows in actual.items()}


def test_actual_contract_omissions_are_found_but_correct_response_passes(audited):
    data, requirements, evidence = audited
    obligations = pr.contract_obligations(requirements, evidence, 'overall')
    assert {o['kind'] for o in obligations} == {'response_deadline', 'design_gate', 'duration_extension'}
    codes = {f['code'] for f in pr.contract_findings(obligations, data['chapters'][0]['latest']['blocks'])}
    assert {'CONTRACT_RESPONSE_MISSING', 'CONTRACT_DESIGN_GATE_MISSING', 'CONTRACT_PERIOD_EXEMPTION'} <= codes
    correct = [{'id': 'b1', 'type': 'paragraph', 'text':
        '承包人在接到发包人通知后24小时内对相关问题作出处理意见，需要现场处理的派人到场。'
        '经发包人内审合格并办理规划相关手续后，方可进入施工图设计。'
        '发包人原因造成延误时，顺延期限由双方根据实际影响确定。'}]
    assert pr.contract_findings(obligations, correct) == []


def plan():
    return {'id': 't', 'type': 'table', 'caption': '拟定阶段进度安排', 'headers': ps.HEADERS,
        'rows': [['勘察', 'D1', 'D8', '合同起算与进场条件', '勘察成果', '勘察负责人'],
                 ['初步设计', 'D9', 'D18', '专业提资及内部校审', '初设成果', '设计负责人'],
                 ['施工图及提交', 'D19', 'D30', '发包人内审合格并办理规划手续', '施工图及出版成果', '项目负责人']]}


def test_proposed_days_allowed_only_in_valid_bounded_plan(audited):
    _, _, evidence = audited
    block = plan()
    assert ps.validated(block, evidence)
    assert not cg._sanitize_numbers([block], [], [], evidence, set(), [], [])
    for row, column, value in [(1, 2, 'D31'), (1, 1, 'D10'), (0, 4, '地勘孔深8米')]:
        changed = deepcopy(plan()); changed['rows'][row][column] = value
        assert not ps.validated(changed, evidence)
    assert cg._sanitize_numbers([{'id': 'p', 'type': 'paragraph', 'text': '桥梁跨度19米。'}], [], [], evidence, set(), [], [])
    with_duration=plan();with_duration['caption']+='（30日历天）'
    assert ps.validated(with_duration,evidence)
    changed = plan(); changed['caption'] += '：桥梁跨度19米'
    assert not ps.validated(changed, evidence)
    assert ps.duration([S(text='勘察设计总周期为9999999999日历天')]) is None


def test_sequence_numbers_are_not_professional_parameters():
    skill = skills.load_skill(root=ROOT)
    table = {'id': 't', 'type': 'table', 'headers': ['序号', '职责'],
        'rows': [[str(i), '负责洪峰流量与断面资料衔接'] for i in range(1, 8)]}
    assert 'SKILL_NUMERIC_TERM_UNSUPPORTED' not in {i['code'] for i in skills.review_generated_content(skill, [table], [])}
    table['rows'][0][1] = '洪峰流量为19立方米每秒'
    assert 'SKILL_NUMERIC_TERM_UNSUPPORTED' in {i['code'] for i in skills.review_generated_content(skill, [table], [])}
    assert not style_lint._repeated_ngram('项目负责人、专业负责人、水工专业负责人、水文专业负责人负责专业衔接。')
    assert style_lint._repeated_ngram('按招标文件载明的服务期限按招标文件载明。')


def test_library_candidates_are_not_a_confirmed_project_roster():
    assert pr.missing_materials('personnel', [], {'items': [{'usable_for_assignment': True}]}, None)


def test_empty_research_configuration_does_not_spend_model_rounds(monkeypatch):
    from app.services import research_tools
    monkeypatch.setattr(research_tools, 'load_allowlist', lambda: [])
    monkeypatch.setattr(cg.chapter_research, 'run_research', lambda *a, **kw: pytest.fail('Empty allowlist must fail fast'))
    result = cg._configured_research(None, None, None, '2026-11-12')
    assert result.triggered and not result.ok and not result.sources and not result.tool_calls
    assert result.stop_reason == 'configuration_unavailable'


@pytest.mark.parametrize('title,category,quote', [
    ('团队人员配置', 'personnel', '项目负责人具有水利类高级职称，人员不得重复任职。'),
    ('履约能力', 'scoring', '具有水利类勘察设计业绩，提供合同证明。')])
def test_no_resources_produces_pending_draft_without_model_calls(as_alice, monkeypatch, title, category, quote):
    from app.db import SessionLocal
    from app.models import Chapter, Project, User
    from app.seed import USER_ALICE
    from tests.test_d8_chapters import _req
    pid = as_alice.post('/api/v1/projects', json={'name': '真实材料缺项回归', 'engineering_type': 'river', 'service_stage': '勘察设计'}).json()['id']
    rid = _req(pid, quote, category=category, status='confirmed')
    skill = skills.load_skill(root=ROOT)
    monkeypatch.setattr(cg.skill_service, 'try_load_skill', lambda **kw: (skill, None))
    monkeypatch.setattr(cg, 'quality_client', lambda *a: S(model='stub'))
    monkeypatch.setattr(cg, '_call_json', lambda *a, **kw: pytest.fail('缺材料不应调用模型'))
    with SessionLocal() as db:
        p = db.get(Project, UUID(pid)); actor = db.get(User, USER_ALICE)
        c = Chapter(tenant_id=p.tenant_id, project_id=p.id, title=title, level=1, order_no=1,
                    section_key='scoring:4', target_length=1800, requirement_revision_ids=[rid], archived=False)
        db.add(c); db.commit()
        result = cg.generate_chapter(db, actor, c)
        revision = result['revision']
        assert revision['input_snapshot']['business_materials']['status'] == 'needs_materials'
        assert revision['input_tokens'] == revision['output_tokens'] == 0
        assert all(r['coverage'] == 'unaddressed' for r in revision['requirement_responses'])
        assert any(i['code'] == 'BUSINESS_MATERIALS_REQUIRED' for i in result['issues'])


def test_nonsectional_generation_repairs_real_numeric_citation(as_alice, monkeypatch):
    from app.db import SessionLocal
    from app.models import Chapter, Project, User
    from app.seed import USER_ALICE
    from tests.test_d8_chapters import _req, _block
    pid = as_alice.post('/api/v1/projects', json={'name': '非分节引用修复回归', 'engineering_type': 'river', 'service_stage': '初设'}).json()['id']
    source_id = _block(pid, '治理河段长度为372m，成果应经过三级复核。')
    rid = _req(pid, '成果应经过三级复核。', category='personnel', status='confirmed', source_ids=[source_id])
    # New quality scoring requirement must be recovered even though this old
    # chapter only retains a legacy common mapping.
    score_id = _req(pid, '供应商提供质量安全保障方案，包括质量、保密和安全措施。', category='scoring', status='confirmed', source_ids=[source_id])
    skill = skills.load_skill(root=ROOT)
    monkeypatch.setattr(cg.skill_service, 'try_load_skill', lambda **kw: (skill, None))
    monkeypatch.setattr(cg, 'quality_client', lambda *a: S(model='stub'))
    calls = []
    def call(client, system, prompt, validator, **kw):
        purpose = kw.get('purpose'); calls.append(purpose)
        if purpose == 'chapter':
            data = {'blocks': [{'id': 'b1', 'type': 'paragraph', 'text': '治理河段长度为372m。各专业独立校核成果。'}],
                    'claims': [], 'requirement_responses': [], 'open_questions': []}
        elif purpose == 'overview-evidence-repair':
            payload = json.loads(prompt)
            data = {'blocks': payload['blocks'], 'claims': [{'id': 'c1', 'block_id': 'b1',
                'quote': '治理河段长度为372m。', 'quote_type': 'paraphrase', 'claim_type': 'normative_requirement',
                'source_ids': [source_id], 'fact_refs': []}]}
        elif purpose == 'proposal-quality-review':
            data = {'findings': []}
        else:
            pytest.fail(f'Unexpected model operation: {purpose}')
        validator(data)
        return data, {'model': 'stub', 'input_tokens': 1, 'output_tokens': 1, 'retries': 0}
    monkeypatch.setattr(cg, '_call_json', call)
    with SessionLocal() as db:
        p = db.get(Project, UUID(pid)); actor = db.get(User, USER_ALICE)
        chapter = Chapter(tenant_id=p.tenant_id, project_id=p.id, title='质量安全保障方案', level=1, order_no=1,
                          section_key='scoring:2', target_length=1800, requirement_revision_ids=[rid], archived=False)
        db.add(chapter); db.commit()
        result = cg.generate_chapter(db, actor, chapter, enforce_length=False)
        revision = result['revision']; snap = revision['input_snapshot']
        assert score_id in snap['requirement_revision_ids'] and score_id in snap['requirement_routing']['added_ids']
        assert snap['numeric_repair']['attempted'] and snap['numeric_repair']['applied']
        assert '372m' in revision['blocks'][0]['text'] and revision['claims']
        assert not any(i['code'] == 'EVIDENCE_REGEN_REQUIRED' for i in result['issues'])
        assert 'overview-evidence-repair' in calls
