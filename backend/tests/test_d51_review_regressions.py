"""Independent D43-D50 review probes: scope, numeric identity and stale conclusions."""
from types import SimpleNamespace as S
import pytest
from app.services import skills, personnel, regional_indicators as ri, chapter_context, docx_export
from app.services import chapter_generation as cg


@pytest.mark.parametrize('text,expected', [
    ('总量25.30km，分段10.20加14.09等于24.29km，存在实质差异。', False),
    ('总量25.30km与分段合计10.20km加14.09km等于24.29km存在实质差异。', False),
    ('总量25.30km等于分段合计24.29km。', True),
    ('分段10.20加14.09等于25.30km。', True),
    ('分段10.20加14.09等于24.29km，与总量25.30km一致。', True),
])
def test_correct_component_arithmetic_is_not_total_agreement(text, expected):
    from app.services.consistency_rules import _claims_equal
    assert _claims_equal(text) is expected


@pytest.mark.parametrize('title', ['后续服务人员安排', '勘察设计人员后续服务', '拟投入设备配置'])
def test_non_roster_chapter_does_not_query_named_personnel(monkeypatch, title):
    def unexpected(*a, **kw):
        pytest.fail('Non-roster chapter must not query/import the full named roster')
    monkeypatch.setattr(personnel, 'query_for_ai', unexpected)
    result = personnel.chapter_candidates(None, None, S(name='样本项目'), S(title=title))
    assert result['person_ids'] == [] and result['prompt'] == ''


def test_followup_context_beats_personnel_words():
    assert skills.select_chapter_guidance('勘察设计人员后续服务')['key'] == 'followup'
    assert skills.select_chapter_guidance('拟投入的勘察设计人员')['key'] == 'personnel'


def _blocks(*texts):
    return [dict(id=f'b{i}', type='paragraph', text=t) for i, t in enumerate(texts)]


def test_precision_keeps_new_and_cumulative_separate():
    assert ri.detect_precision_variants(_blocks('全县新增苹果种植面积2万亩。', '全县累计苹果种植面积10万亩。')) == []


def test_precision_does_not_compare_incompatible_area_units():
    issues = ri.detect_precision_variants(_blocks('苹果种植面积1万亩。', '苹果种植面积666.67公顷。'))
    assert not any(i['severity'] == 'major' for i in issues)


def test_one_dated_value_does_not_hide_undated_conflict():
    issues = ri.detect_precision_variants(_blocks('2024年苹果种植面积10万亩。', '苹果种植面积53000亩。'))
    assert any(i['severity'] == 'major' for i in issues)


def test_different_stat_years_are_legitimate():
    assert ri.detect_precision_variants(_blocks('2023年苹果种植面积10万亩。', '2024年苹果种植面积53000亩。')) == []


def test_stale_response_is_not_summarized_as_all_addressed():
    revision = S(content_json={'requirement_responses': [
        dict(coverage='addressed', review_basis_stale=True)]}, needs_recheck=False)
    lines = chapter_context._summary_sentences(S(objective='说明服务安排。', title='后续服务'), revision, [])
    assert not any('均已作响应' in s for s in lines)
    assert any('复核' in s for s in lines)


def test_paragraph_anchor_is_not_a_page_number():
    label = docx_export._page_location({'document_title': '正式方案', 'printed_page': 'tbl0005/p2690后'})
    assert '第 2690 页' not in label
    assert '段落 2690' in label and '表格 0005' in label


@pytest.mark.parametrize('rows', [
    [['项目负责人','无'],['专业负责人','设计负责人/勘察负责人']],
    [['项目负责人','专业负责人'],['专业负责人','项目负责人']],
    [['项目负责人']],
])
def test_generation_rejects_org_tables_that_would_break_export(rows):
    data={'blocks':[{'id':'b1','type':'table','headers':['岗位','上级岗位'],'rows':rows}]}
    with pytest.raises(ValueError):
        cg._chapter_validator(data)


def test_generation_accepts_resolvable_org_table():
    cg._chapter_validator({'blocks':[{'id':'b1','type':'table','headers':['岗位','上级岗位'],
        'rows':[['项目负责人','无'],['专业负责人','项目负责人']]}]})


def test_generation_brief_is_sent_after_sources_and_changes_package_hash(tmp_path):
    import shutil
    import yaml
    root = tmp_path/'skills'
    package = root/'water_design_v1'
    shutil.copytree(skills.load_skill()['root'], package, ignore=shutil.ignore_patterns('versions'))
    manifest_path = package/'manifest.yaml'
    manifest = yaml.safe_load(manifest_path.read_text('utf-8'))
    manifest['generation_brief_file'] = 'brief.md'
    manifest_path.write_text(yaml.safe_dump(manifest, allow_unicode=True), 'utf-8')
    brief = '直接写工作安排，内部自证说明留在正文之外。'
    (package/'brief.md').write_text(brief, 'utf-8')
    skill = skills.load_skill(root=root)
    assert brief in skills.build_prompt_fragment(skill, '后续服务人员安排')
    _, prompt = cg._build_chapter_prompt(
        S(name='项目', engineering_type='river', service_stage='实施阶段'),
        S(title='后续服务人员安排', objective='说明现场配合', target_length=3000),
        [], [], [S(id='source', text='很长的来源原文。'*2000, page_no=3)], {}, None,
        generation_brief=skill['generation_brief'])
    assert prompt.endswith(brief)
    assert prompt.index('【成稿要求：') > prompt.index('原文证据白名单')
    before = skill['content_hash']
    (package/'brief.md').write_text(brief+'不编写已调查结论。', 'utf-8')
    assert skills.load_skill(root=root)['content_hash'] != before
    (package/'brief.md').unlink()
    with pytest.raises(skills.SkillError, match='不可读'):
        skills.load_skill(root=root)


def test_rollback_removes_new_brief_and_cards_and_restores_exact_hash(tmp_path):
    import shutil
    import yaml
    root=tmp_path/'skills'; package=root/'water_design_v1'
    shutil.copytree(skills.load_skill()['root'],package,ignore=shutil.ignore_patterns('versions'))
    # Build an explicit pre-brief baseline even when testing a newer package.
    baseline_path=package/'manifest.yaml'
    baseline_manifest=yaml.safe_load(baseline_path.read_text('utf-8'))
    baseline_manifest.pop('generation_brief_file',None)
    baseline_manifest.pop('generation_review_phrases',None)
    baseline_manifest.pop('generation_evidence_review',None)
    baseline_manifest.pop('generation_brief_chapters',None)
    baseline_path.write_text(yaml.safe_dump(baseline_manifest,allow_unicode=True),'utf-8')
    (package/'generation_brief.md').unlink(missing_ok=True)
    old=skills.load_skill(root=root)
    archive=skills.snapshot_current(old)
    original_hash=old['content_hash']
    (package/'generation_brief.md').write_text('新版本成稿说明', 'utf-8')
    (package/'chapters/extra.md').write_text('新增章节', 'utf-8')
    path=package/'manifest.yaml'; manifest=yaml.safe_load(path.read_text('utf-8'))
    manifest.update(version='9.0.0', generation_brief_file='generation_brief.md')
    path.write_text(yaml.safe_dump(manifest,allow_unicode=True),'utf-8')
    current=skills.load_skill(root=root)
    skills.restore_snapshot(current,old['version'])
    assert skills.load_skill(root=root)['content_hash']==original_hash
    assert archive.exists() and (package/'versions/9.0.0/generation_brief.md').exists()
    assert not (package/'generation_brief.md').exists()
    assert not (package/'chapters/extra.md').exists()


@pytest.mark.parametrize('title,expected', [('后续服务人员安排', False),
    ('拟投入设备配置', False), ('拟投入的勘察设计人员', True)])
def test_generation_uses_same_roster_intent_for_prompt_and_table(as_alice, monkeypatch, title, expected):
    import json
    from uuid import UUID, uuid4
    from app.db import SessionLocal
    from app.models import RequirementRevision
    from app.seed import TENANT_DEMO
    from app.llm import LLMResult
    from app.services import resource_context
    p = as_alice.post('/api/v1/projects', json={'name':'章节职责测试', 'engineering_type':'river', 'service_stage':'实施阶段'}).json()
    with SessionLocal() as db:
        r = RequirementRevision(tenant_id=TENANT_DEMO, project_id=UUID(p['id']),
            logical_id=uuid4(), revision=1, category='service', scope_type='project_common',
            quote='应说明工作组织与服务安排。', status='candidate', mandatory=True, is_disqualifying=False)
        db.add(r); db.commit(); rid=str(r.id)
    created=as_alice.post(f"/api/v1/projects/{p['id']}/chapters", json={
        'title':title, 'requirement_revision_ids':[rid], 'target_length':3000})
    assert created.status_code==201, created.text
    calls=[]; prompts=[]
    monkeypatch.setattr(resource_context, 'adopted_personnel_table', lambda *a, **kw: calls.append('table'))
    # The real candidate adapter must return before accessing DB for non-roster
    # titles; positive roster lookup is isolated from shared test-library rows.
    monkeypatch.setattr(personnel, 'query_for_ai', lambda *a, **kw: {'total':0,'items':[]})
    data={'blocks':[{'id':'b1','type':'paragraph','text':'项目负责人组织相关专业人员处理现场问题，并登记回复结果。'}],
          'claims':[], 'open_questions':[], 'requirement_responses':[
              {'requirement_id':rid,'block_ids':['b1'],'coverage':'addressed','note':'说明工作安排'}]}
    class Stub:
        model='stub'
        def chat(self, system, messages, **kw):
            prompts.append(messages[0]['content'])
            return LLMResult(text=json.dumps(data,ensure_ascii=False), thinking='',model='stub',input_tokens=1,output_tokens=1,raw={})
    monkeypatch.setattr(cg, 'AnthropicCompatClient', Stub)
    response=as_alice.post(f"/api/v1/chapters/{created.json()['id']}/generate", json={})
    assert response.status_code==200, response.text
    assert bool(calls)==expected
    assert any('没有可查询的有来源人员' in prompt for prompt in prompts)==expected
