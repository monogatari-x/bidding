"""Org chapters need authorized roles, not a second named CV/qualification table."""
from types import SimpleNamespace as S
from uuid import uuid4
import pytest
from app.services import chapter_plan, resource_context
from tests.test_d26_personnel_resource import roster


def test_organization_projects_roles_only_from_verified_resource(roster):
    db, project, fact, source, _, _ = roster
    result = resource_context.organization_role_context(db, project, [fact], [source], as_of='2026-01-14')
    assert result['person_count'] == 15
    assert result['roles'] == [{'岗位': '专业负责人', '人数': 15}]
    assert result['source_id'] == str(source.id) and result['historical_replay_only']
    assert '人员0' not in str(result) and 'CERT-0' not in str(result)
    assert '逐字' in result['prompt']


@pytest.mark.parametrize('change', ['no_confirmation', 'wrong_date', 'missing_source', 'private', 'wrong_tenant', 'changed_hash'])
def test_org_projection_cannot_bypass_adopted_resource_guards(roster, change):
    db, project, fact, source, version, doc = roster
    sources = [source]
    if change == 'no_confirmation': fact.confirmation_id = None
    if change == 'wrong_date': fact.conditions['valid_replay_as_of'] = '2025-01-14'
    if change == 'missing_source': sources = []
    if change == 'private': doc.classification = 'private'
    if change == 'wrong_tenant': doc.tenant_id = uuid4()
    if change == 'changed_hash': version.sha256 = '0' * 64
    if change in ('no_confirmation', 'wrong_date'):
        assert resource_context.organization_role_context(db, project, [fact], sources, as_of='2026-01-14') is None
    else:
        with pytest.raises(Exception):
            resource_context.organization_role_context(db, project, [fact], sources, as_of='2026-01-14')


@pytest.mark.parametrize('section', ['项目负责人与专业岗位职责', '人员配置与保密管理', '设计输入与成果控制'])
def test_org_section_role_takes_precedence_over_design_and_named_personnel(section):
    point = chapter_plan._section_point(section, S(title='勘察设计机构设置（框图）、岗位职责'))
    assert '总体布置' not in point and '逐人保留来源字段' not in point
    assert any(word in point for word in ('岗位', '责任'))


def test_personnel_chapter_retains_exact_full_named_roster_instruction():
    point = chapter_plan._section_point('拟投入的勘察设计人员', S(title='拟投入的勘察设计人员'))
    assert '完整人员清单' in point and '逐人' in point


def test_org_generation_injects_roles_and_records_projection_without_cv_table(as_alice, monkeypatch):
    import json
    from uuid import UUID
    from app.db import SessionLocal
    from app.models import RequirementRevision, ChapterRevision
    from app.seed import TENANT_DEMO
    from app.llm import LLMResult
    from app.services import chapter_generation as cg, personnel
    project = as_alice.post('/api/v1/projects', json={'name': '机构章输入隔离', 'engineering_type': 'river', 'service_stage': '实施阶段'}).json()
    with SessionLocal() as db:
        req = RequirementRevision(tenant_id=TENANT_DEMO, project_id=UUID(project['id']), logical_id=uuid4(), revision=1,
            category='service', scope_type='project_common', quote='说明项目机构和岗位职责。', status='candidate', mandatory=True, is_disqualifying=False)
        db.add(req); db.commit(); rid = str(req.id)
    chapter = as_alice.post(f"/api/v1/projects/{project['id']}/chapters", json={
        'title': '勘察设计机构设置（框图）、岗位职责', 'requirement_revision_ids': [rid], 'target_length': 3000}).json()
    role_input = {'source_id': 'source-only', 'adoption_fact_id': 'adoption', 'content_sha256': 'a'*64,
        'as_of': '2026-01-14', 'historical_replay_only': True, 'person_count': 2,
        'roles': [{'岗位': '项目负责人', '人数': 1}, {'岗位': '设计负责人', '人数': 1}],
        'prompt': 'ROLE_PROJECTION_INPUT_ONLY'}
    monkeypatch.setattr(resource_context, 'organization_role_context', lambda *a, **kw: role_input)
    monkeypatch.setattr(resource_context, 'adopted_personnel_table', lambda *a, **kw: pytest.fail('Org must not use the complete CV table path'))
    monkeypatch.setattr(personnel, 'query_for_ai', lambda *a, **kw: pytest.fail('Org must not query the personnel library'))
    data = {'blocks': [{'id': 'b1', 'type': 'paragraph', 'text': '项目负责人组织各专业完成提资和成果校审。'}],
            'claims': [], 'open_questions': [], 'requirement_responses': []}
    prompts = []
    class Stub:
        def chat(self, system, messages, **kw):
            prompts.append(messages[0]['content'])
            return LLMResult(text=json.dumps(data, ensure_ascii=False), thinking='', model='stub', input_tokens=1, output_tokens=1, raw={})
    monkeypatch.setattr(cg, 'AnthropicCompatClient', Stub)
    response = as_alice.post(f"/api/v1/chapters/{chapter['id']}/generate", json={'as_of': '2026-01-14'})
    assert response.status_code == 200, response.text
    assert any('ROLE_PROJECTION_INPUT_ONLY' in p for p in prompts)
    with SessionLocal() as db:
        rev = db.query(ChapterRevision).filter_by(chapter_id=UUID(chapter['id'])).order_by(ChapterRevision.revision.desc()).first()
        assert rev.input_snapshot['organization_role_context']['roles'] == role_input['roles']
        assert rev.input_snapshot['adopted_personnel_table'] is None


def test_numbered_technical_workers_are_grouped_without_exposing_personal_attributes(monkeypatch):
    table = {'source_id': 'source', 'adoption_fact_id': 'fact', 'content_sha256': 'a'*64, 'as_of': '2026-01-14',
        'rows': [{'岗位': '水工专业 / 负责人', '姓名': 'A', '证号': 'private'},
                 {'岗位': '技术人员1', '姓名': 'B', '证号': 'private'},
                 {'岗位': '技术人员2', '姓名': 'C', '证号': 'private'}]}
    monkeypatch.setattr(resource_context, 'adopted_personnel_table', lambda *a, **kw: table)
    result = resource_context.organization_role_context(None, None, [], [], as_of='2026-01-14')
    assert result['roles'] == [{'岗位': '水工专业负责人', '人数': 1}, {'岗位': '技术人员', '人数': 2}]
    assert result['person_count'] == 3 and 'private' not in str(result)
    assert table['rows'][1]['岗位'] == '技术人员1'


def test_org_professional_profile_is_opt_in_by_file_and_chapter_scope(tmp_path):
    import shutil
    from app.services import skills, section_generation as sg
    root = tmp_path / 'skills'
    source = skills.load_skill()
    shutil.copytree(source['root'], root / 'water_design_v1', ignore=shutil.ignore_patterns('versions'))
    (root / 'water_design_v1/organization_sections.yaml').unlink(missing_ok=True)
    loaded = skills.load_skill(root=root)
    org = S(title='勘察设计机构设置（框图）、岗位职责', section_key='content:4')
    river = S(engineering_type='river')
    assert sg.professional_sections(loaded, river, org) is None
    (loaded['root'] / 'organization_sections.yaml').write_text('- title: 机构与岗位\n  point: 岗位关系和职责\n', 'utf-8')
    changed = skills.load_skill(root=root)
    assert changed['content_hash'] != loaded['content_hash']
    assert sg.professional_sections(changed, river, org)[0]['title'] == '机构与岗位'
    assert sg.professional_sections(changed, river, S(title='拟投入的勘察设计人员', section_key='content:6')) is None
    (loaded['root'] / 'organization_sections.yaml').write_text('invalid: value', 'utf-8')
    with pytest.raises(ValueError, match='机构职责'):
        sg.professional_sections(changed, river, org)
