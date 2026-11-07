"""S2 implementation acceptance cases: source repair is explicit, exact and auditable."""
from uuid import UUID, uuid4
from types import SimpleNamespace

import pytest

from app.db import SessionLocal
from app.models import Document, DocumentVersion, FactRevision, SourceBlock, User, Project, ChapterRevision
from app.services import chapter_generation as cg, public_research
from app.services import skills
from app.services import consistency_rules
from app.services.section_generation import professional_sections, generate_sections, validate_business_tables_and_bases
from app.services.source_rebinding import rebind_sources, validate_mapping
from tests.test_d19_research import project
from tests.test_d8_chapters import _chapter, _req


def _pair(db, p):
    a = public_research.store_source(db, p, title='旧件', text='合同工期30日')[0]
    b = public_research.store_source(db, p, title='有效原件', text='合同工期30日')[0]
    old, new = db.get(SourceBlock, UUID(a)), db.get(SourceBlock, UUID(b))
    ov, nv = db.get(DocumentVersion, old.document_version_id), db.get(DocumentVersion, new.document_version_id)
    ov.sha256 = nv.sha256 = 'a' * 64
    od, nd = db.get(Document, ov.document_id), db.get(Document, nv.document_id)
    od.lifecycle_status, od.classification = 'deleted', 'local_only'
    db.flush()
    return a, b, od, nd


def test_source_repair_creates_new_candidate_and_preserves_history(project):
    rid = _req(project, '合同工期30日', status='confirmed', category='service')
    cid = _chapter(project, [rid])
    with SessionLocal() as db:
        p = db.get(Project, UUID(project))
        actor = db.query(User).filter_by(account='alice').one()
        a, b, od, nd = _pair(db, p)
        req = db.get(cg.RequirementRevision, UUID(rid))
        req.source_ids = [a]
        fact = FactRevision(tenant_id=p.tenant_id, project_id=p.id, logical_id=uuid4(), revision=1,
                            key='service_duration', object_label='服务期', value_type='integer',
                            value='30', unit='日', source_ids=[a], status='confirmed')
        db.add(fact)
        db.flush()
        old_fact_id = fact.id
        revision = ChapterRevision(tenant_id=p.tenant_id, chapter_id=UUID(cid), revision=1,
                                    content_json={'blocks': [{'id': 'x', 'text': '旧正文'}]},
                                    input_snapshot={'fact_revision_ids': [str(fact.id)],
                                                    'requirement_revision_ids': [rid]},
                                    status='approved', source_state='checked')
        db.add(revision)
        db.flush()
        result = rebind_sources(db, actor, p.id, {a: b})
        new = db.get(FactRevision, UUID(result['new_revisions']['facts'][str(old_fact_id)]))
        assert new.source_ids == [b] and new.value == '30'
        assert new.status == 'candidate' and new.needs_recheck and new.confirmation_id is None
        assert fact.source_ids == [a] and fact.status == 'superseded'
        assert od.lifecycle_status == 'deleted' and od.classification == 'local_only'
        assert revision.content_json['blocks'][0]['text'] == '旧正文'
        assert revision.needs_recheck and revision.status == 'needs_review'
        assert db.get(cg.Chapter, UUID(cid)).requirement_revision_ids == [result['new_revisions']['requirements'][rid]]
        again = rebind_sources(db, actor, p.id, {a: b})
        assert again['new_revisions'] == {'facts': {}, 'requirements': {}}


@pytest.mark.parametrize('change', ['local_only', 'deleted', 'file_hash', 'body', 'project'])
def test_source_repair_rejects_invalid_replacement(project, change):
    with SessionLocal() as db:
        p = db.get(Project, UUID(project))
        a, b, od, nd = _pair(db, p)
        new = db.get(SourceBlock, UUID(b))
        if change == 'local_only':
            nd.classification = 'local_only'
        elif change == 'deleted':
            nd.lifecycle_status = 'deleted'
        elif change == 'file_hash':
            db.get(DocumentVersion, new.document_version_id).sha256 = 'b' * 64
        elif change == 'body':
            new.text = '合同工期99日'
        elif change == 'project':
            # Simulate another project boundary without flushing an invalid foreign key.
            nd.project_id = uuid4()
        with db.no_autoflush:
            with pytest.raises(ValueError):
                validate_mapping(db, p, {a: b})


def test_local_only_active_source_cannot_leak_through_fact_prompt(project):
    with SessionLocal() as db:
        p = db.get(Project, UUID(project))
        _, bid, _, doc = _pair(db, p)
        fact = SimpleNamespace(id=uuid4(), source_ids=[bid], value='保密99')
        doc.classification = 'local_only'
        db.flush()
        assert not cg._resolve_evidence(db, p.id, [bid])[0]
        kept, rejected = cg._filter_sourced_records(db, p.id, [fact])
        assert kept == [] and rejected == [fact]


def test_engineering_segment_requires_local_count_and_rejects_99():
    fid = str(uuid4())
    fact = SimpleNamespace(id=fid, key='project_scale', value='本工程共分2段', source_ids=['x'])
    blocks = [{'id': 'ok', 'type': 'paragraph', 'text': '第1段与第2段分别复核。'},
              {'id': 'bad', 'type': 'paragraph', 'text': '第99段开展调查。'},
              {'id': 'no_ref', 'type': 'paragraph', 'text': '第1段开展调查。'},
              {'id': 'quantity', 'type': 'paragraph', 'text': '第1段采用99米堤宽。'}]
    claims = [{'block_id': b['id'], 'fact_refs': [fid], 'source_ids': []} for b in blocks if b['id'] != 'no_ref']
    segment_issues = cg._segment_reference_issues(blocks, [fact])
    assert [i['block_id'] for i in segment_issues] == ['bad']
    issues = []
    redacted = cg._sanitize_numbers(blocks, claims, [fact], [], {'2'}, issues, [])
    assert blocks[0]['text'] == '第1段与第2段分别复核。'
    assert set(redacted) == {'bad', 'no_ref', 'quantity'}
    assert '99' not in blocks[3]['text']


def test_citing_individual_segment_fact_is_sufficient_for_its_own_ordinal():
    fact = SimpleNamespace(id='segment2', key='river_length', value='8.0', conditions={'segment': '2'})
    blocks = [{'id': 'a', 'type': 'paragraph', 'text': '第2段治理河长8.0km。'}]
    claims = [{'block_id': 'a', 'fact_refs': ['segment2'], 'source_ids': []}]
    assert not cg._sanitize_numbers(blocks, claims, [fact], [], {'8'}, [], [])
    blocks = [{'id': 'a', 'type': 'paragraph', 'text': '第99段治理河长8.0km。'}]
    assert cg._sanitize_numbers(blocks, claims, [fact], [], {'8'}, [], [])


def test_non_numeric_invalid_citation_is_sent_to_configured_repair():
    from app.services.chapter_repair import repair_overview
    from app.llm import LLMResult
    class Client:
        def chat(self, *args, **kwargs):
            import json
            return LLMResult(text=json.dumps({'blocks': [{'id': 'x', 'type': 'paragraph', 'text': '拟开展边界核对。'}],
                                               'claims': []}), thinking='', model='stub', input_tokens=1, output_tokens=1, raw={})
    blocks = [{'id': 'x', 'type': 'paragraph', 'text': '拟开展边界核对。'}]
    repair, _ = repair_overview(Client(), blocks, [], [], [], set(), {},
                                SimpleNamespace(sources=[], public_alias={}), {}, issue_targets=['x'])
    assert repair['attempted'] and repair['applied'] and repair['block_ids'] == ['x']


def test_fact_source_alias_requires_same_claim_fact_ref_and_known_provenance():
    fid, sid, unknown = str(uuid4()), str(uuid4()), str(uuid4())
    block = {'id': 'a', 'type': 'paragraph', 'text': '服务期限按合同约定。'}
    raw = {'block_id': 'a', 'quote': block['text'], 'quote_type': 'paraphrase',
           'claim_type': 'normative_requirement', 'fact_refs': [fid], 'source_ids': [fid]}
    issues = []
    claims = cg._normalize_claims([raw], [block], {sid}, {fid}, issues, fact_source_map={fid: [sid]})
    assert claims[0]['source_ids'] == [sid]
    assert [i['code'] for i in issues] == ['CLAIM_SOURCE_FACT_ALIAS_RESOLVED']
    raw['source_ids'] = [unknown]
    issues = []
    cg._normalize_claims([raw], [block], {sid}, {fid}, issues, fact_source_map={fid: [sid]})
    assert any(i['code'] == 'INVALID_SOURCE_ID' for i in issues)


def test_sanitization_removes_entire_broken_sentence_and_keeps_supported_sentence():
    blocks = [{'id': 'a', 'type': 'paragraph', 'text': '第【待核实】段采用【待核实】米堤宽。保留独立检查记录。'},
              {'id': 'b', 'type': 'paragraph', 'text': '气温【待核实】摄氏度。'}]
    assert cg._finalize_placeholders(blocks) == 3
    assert blocks[0]['text'] == '保留独立检查记录。'
    assert blocks[1]['text'] == cg.REGEN_REQUIRED_TEXT
    assert '按招标文件载明' not in str(blocks)


def test_unit_review_compares_metrics_instead_of_global_substrings():
    skill = {'rules': [{'code': 'U', 'type': 'unit_mixed', 'unit_groups': [['%', '‰'], ['m', 'mm'], ['m³/s', 'L/s']]}]}
    def review(text):
        return skills.review_generated_content(skill, [{'id': 'x', 'type': 'paragraph', 'text': text}], [])
    assert not review('经济增长7.6%，河床比降4.9‰。')
    assert not review('河道宽度30m，年降水量1113mm。')
    assert not review('年降水量1113mm。')  # mm must not also match bare m.
    assert not review('河床比降0.49%，换算为4.9‰。')
    assert review('上游比降0.49%，下游比降4.9‰。')
    assert review('流量20m³/s，支流5L/s。')


def test_stability_guide_reaches_real_section_prompt(tmp_path):
    skill = skills.load_skill()
    sections = professional_sections(skill, SimpleNamespace(engineering_type='river'),
                                     SimpleNamespace(title='勘察设计说明和勘察设计方案'))
    section = next(s for s in sections if s['title'] == '结构稳定与渗流复核安排')
    prompts = []
    def call(client, system, prompt, validate, **kwargs):
        prompts.append(system)
        value = {'blocks': [{'id': 'a', 'type': 'heading', 'level': 2, 'text': section['title']}],
                 'claims': [], 'open_questions': [], 'requirement_responses': []}
        validate(value)
        return value, {'model': 'stub'}
    generate_sections(call, SimpleNamespace(model='stub'), '编制规则', '输入', [section], lambda x: None,
                      checkpoint_dir=tmp_path)
    assert '独立检查' in prompts[0] and '渗流出口' in prompts[0]
    assert '全部已满足' in prompts[0] and '公式' not in section['title']


@pytest.mark.parametrize('case', ['missing_topic', 'heading_only'])
def test_professional_subtopic_requires_actual_content(case):
    section = {'title': '水文', 'strict_structure': True, 'subtopics': [{'title': '方法选择', 'point': '按资料条件论证'}]}
    value = {'blocks': [{'id': 'a', 'type': 'heading', 'level': 2, 'text': '水文'}],
             'claims': [], 'open_questions': [], 'requirement_responses': []}
    if case == 'heading_only':
        value['blocks'].append({'id': 'b', 'type': 'heading', 'level': 3, 'text': '方法选择'})
    def call(client, system, prompt, validate, **kwargs):
        validate(value)
        return value, {}
    with pytest.raises(ValueError, match='三级主题'):
        generate_sections(call, SimpleNamespace(model='stub'), '', '', [section], lambda x: None)


def test_professional_subtopic_contract_is_consumed_and_accepts_real_body():
    section = {'title': '水文', 'strict_structure': True, 'subtopics': [{'title': '方法选择', 'point': '按资料条件论证'}]}
    value = {'blocks': [{'id': 'a', 'type': 'heading', 'level': 2, 'text': '水文'},
                        {'id': 'b', 'type': 'heading', 'level': 3, 'text': '方法选择'},
                        {'id': 'c', 'type': 'paragraph', 'text': '资料系列满足条件时采用频率分析，并作独立对照。'}],
             'claims': [], 'open_questions': [], 'requirement_responses': []}
    def call(client, system, prompt, validate, **kwargs):
        assert '"title": "方法选择"' in system and '"requirements": "按资料条件论证"' in system
        validate(value)
        return value, {}
    result, _ = generate_sections(call, SimpleNamespace(model='stub'), '', '', [section], lambda x: None)
    assert result['blocks'][2]['text'] == value['blocks'][2]['text']


def test_derived_difference_records_operands_expression_unit_and_precision():
    facts = [{'id': 't', 'key': 'embankment_length', 'object_label': '总长', 'value': '25.30', 'unit': 'km', 'conditions': {'total': True}},
             {'id': 'a', 'key': 'embankment_length', 'object_label': '第1段', 'value': '10.20', 'unit': 'km', 'conditions': {'segment': '1'}},
             {'id': 'b', 'key': 'embankment_length', 'object_label': '第2段', 'value': '14.09', 'unit': 'km', 'conditions': {'segment': '2'}}]
    result = consistency_rules.check_numeric_consistency(facts)[0]
    assert result['status'] == 'conflict' and result['sum'] == '24.29' and result['diff'] == '1.01'
    audit = result['derivation']
    assert audit['operand_fact_ids'] == ['t', 'a', 'b']
    assert audit['difference_expression'] == 'abs(25.30 - (10.20 + 14.09))'
    assert audit['unit'] == 'km' and audit['operand_decimal_places'] == {'t': 2, 'a': 2, 'b': 2}


def test_rejected_section_keeps_failure_evidence_without_caching_as_success(tmp_path):
    import json
    from app.llm import LLMError, LLMResult
    section = {'title': '环境保护', 'strict_structure': True,
               'subtopics': [{'title': '环境现状与保护对象'}]}
    bad = json.dumps({'blocks': [{'id': 'a', 'type': 'heading', 'level': 2, 'text': '环境保护'}]}, ensure_ascii=False)
    class Client:
        model = 'stub'
        def chat(self, *args, **kwargs):
            return LLMResult(text=bad, thinking='', model='stub', input_tokens=2, output_tokens=3, raw={})
    with pytest.raises(LLMError, match='三级主题') as failure:
        generate_sections(cg._call_json, Client(), '', '', [section], lambda x: None,
                          checkpoint_dir=tmp_path)
    assert bad not in str(failure.value)
    assert not list(tmp_path.rglob('001.json'))
    evidence = list(tmp_path.rglob('failures/*.json'))
    assert len(evidence) == 1
    saved = json.loads(evidence[0].read_text('utf-8'))
    assert len(saved['invalid_attempts']) == 2
    assert all(x['model_output'] == bad for x in saved['invalid_attempts'])


@pytest.mark.parametrize('table', [
    {'caption': '仅有表名'},
    {'headers': ['任务', '设备'], 'rows': []},
    {'headers': ['任务', '设备'], 'rows': [['任务只有一列']]},
])
def test_section_rejects_tables_that_would_be_discarded(table):
    value = {'blocks': [{'id': 't', 'type': 'table', **table}]}
    def call(client, system, prompt, validate, **kwargs):
        validate(value)
        return value, {}
    with pytest.raises(ValueError, match='表格必须'):
        generate_sections(call, SimpleNamespace(model='stub'), '', '', [{'title': '测量'}], lambda x: None)


def test_section_accepts_table_with_real_cells():
    value = {'blocks': [{'id': 't', 'type': 'table', 'headers': ['任务', '设备'],
                         'rows': [['控制测量', '定位测量设备']]}]}
    def call(client, system, prompt, validate, **kwargs):
        validate(value)
        return value, {}
    result, _ = generate_sections(call, SimpleNamespace(model='stub'), '', '', [{'title': '测量'}], lambda x: None)
    assert result['blocks'][0]['rows'] == value['blocks'][0]['rows']


@pytest.mark.parametrize('decoration,accepted', [('：按资料条件论证', True), ('：不同方法都算', False)])
def test_topic_heading_normalization_only_accepts_exact_supplied_instruction(decoration, accepted):
    section = {'title': '水文', 'strict_structure': True,
               'subtopics': [{'title': '方法选择', 'point': '按资料条件论证'}]}
    value = {'blocks': [{'id': 'a', 'type': 'heading', 'level': 2, 'text': '水文'},
                        {'id': 'b', 'type': 'heading', 'level': 3, 'text': '方法选择'+decoration},
                        {'id': 'c', 'type': 'paragraph', 'text': '分析系列可靠性，选择频率分析并独立复核。'}]}
    def call(client, system, prompt, validate, **kwargs):
        validate(value)
        return value, {}
    if not accepted:
        with pytest.raises(ValueError, match='缺少'):
            generate_sections(call, SimpleNamespace(model='stub'), '', '', [section], lambda x: None)
        return
    result, usage = generate_sections(call, SimpleNamespace(model='stub'), '', '', [section], lambda x: None)
    assert result['blocks'][1]['text'] == '方法选择'
    assert usage['structure_normalizations'][0]['original'] == '方法选择：按资料条件论证'
    assert usage['structure_normalizations'][0]['canonical'] == '方法选择'


def test_section_does_not_silently_discard_claim_in_body_blocks():
    def call(client, system, prompt, validate, **kwargs):
        value = {'blocks': [{'id': 'bad', 'type': 'claim', 'quote': '不能丢失的引用'}]}
        validate(value)
        return value, {}
    with pytest.raises(ValueError, match='顶层claims'):
        generate_sections(call, SimpleNamespace(model='stub'), '', '', [{'title': '施工组织'}], lambda x: None)


@pytest.mark.parametrize('status,date,confirmation,matched,accepted', [
    ('confirmed', '2026-01-14', True, True, True),
    ('candidate', '2026-01-14', True, True, False),
    ('confirmed', '2026-01-15', True, True, False),
    ('confirmed', '2026-01-14', False, True, False),
    ('confirmed', '2026-01-14', True, False, False),
])
def test_human_adopted_basis_preserves_conflict_and_requires_exact_binding(status, date, confirmation, matched, accepted):
    results = [{'metric': 'length', 'status': 'conflict', 'total': {'fact_id': 't', 'value': '25.30'},
                'components': [{'fact_id': 'a'}, {'fact_id': 'b'}], 'sum': '24.29', 'diff': '1.01'}]
    adoption = SimpleNamespace(id='adoption', key='numeric_basis_adoption', status=status,
        confirmation_id='human' if confirmation else None, source_ids=['decision'], value='总量控制，保留差异',
        conditions={'metric': 'length', 'valid_replay_as_of': date, 'total_fact_id': 't' if matched else 'other',
                    'component_fact_ids': ['a', 'b'], 'adopted_total': '25.30'})
    actual = consistency_rules.attach_adopted_bases(results, [adoption], as_of='2026-01-14')[0]
    assert ('adopted_basis' in actual) == accepted
    assert actual['status'] == 'conflict' and actual['diff'] == '1.01'
    assert 'adopted_basis' not in results[0]
    if accepted:
        assert actual['adopted_basis']['arithmetic_conflict_resolved'] is False


@pytest.mark.parametrize('change', ['none', 'missing', 'quantity_swap', 'invented_model', 'unit_added', 'audit_leak', 'internal_header'])
def test_resource_table_must_preserve_all_source_fields_without_audit_prose(change):
    from copy import deepcopy
    columns=['设备名称','型号规格','原表数量','原表用途']
    display=['设备名称','型号规格','数量','用途']
    rows=[['测量设备','TYPE-A','3','勘察'],['试验设备','TYPE-B','1','勘察']]
    section={'resource_table':{'columns':columns,'rows':[dict(zip(columns,r)) for r in rows]}}
    value={'blocks':[{'id':'t','type':'table','headers':display,'rows':deepcopy(rows)}]}
    if change=='missing':value['blocks'][0]['rows'].pop()
    if change=='quantity_swap':
        value['blocks'][0]['rows'][0][2]='1';value['blocks'][0]['rows'][1][2]='3'
    if change=='invented_model':value['blocks'][0]['rows'][0][1]='TYPE-C'
    if change=='unit_added':value['blocks'][0]['rows'][0][2]='3台'
    if change=='audit_leak':value['blocks'].append({'id':'p','type':'paragraph','text':'本历史回放采用原正式方案。'})
    if change=='internal_header':value['blocks'][0]['headers']=columns
    if change=='none':validate_business_tables_and_bases(value,section)
    else:
        with pytest.raises(ValueError):validate_business_tables_and_bases(value,section)


def test_numeric_basis_must_be_disclosed_in_business_paragraph_not_only_metadata():
    section={'numeric_bases':[{'total':'25.30','sum':'24.29','difference':'1.01','components':['10.20','14.09']}]}
    with pytest.raises(ValueError,match='范围说明'):
        validate_business_tables_and_bases({'blocks':[{'type':'paragraph','text':'总量按25.30km控制。'}]},section)
    validate_business_tables_and_bases({'blocks':[{'type':'paragraph',
        'text':'总长25.30km，分段10.20km、14.09km合计24.29km，相差1.01km，总量按25.30km控制，分段保留。'}]},section)


@pytest.mark.parametrize('change',['none','wrong_date','unconfirmed','file_tampered','local_only','cross_project'])
def test_structured_resource_context_checks_scope_status_date_and_file(project,tmp_path,monkeypatch,change):
    import json
    from fastapi import HTTPException
    from app import storage
    from app.services.resource_context import adopted_equipment_table
    monkeypatch.setattr(storage,'_root',lambda:tmp_path)
    content=json.dumps({'rows':[['序号','设备名称','型号规格','数量','用途'],['','仪器','MODEL','1','勘察']]}).encode()
    key,sha,size=storage.save(content)
    with SessionLocal() as db:
        p=db.get(Project,UUID(project))
        bid=public_research.store_source(db,p,title='设备选集',text='仪器 MODEL 1',original_bytes=content,
                                          classification='redacted_allowed',role='reference')[0]
        block=db.get(SourceBlock,UUID(bid));version=db.get(DocumentVersion,block.document_version_id)
        fact=SimpleNamespace(id=uuid4(),key='historical_equipment_replay_adoption',status='confirmed',
            confirmation_id=uuid4(),project_id=p.id,tenant_id=p.tenant_id,source_ids=[bid],
            conditions={'valid_replay_as_of':'2026-01-14'})
        if change=='wrong_date':fact.conditions={'valid_replay_as_of':'2026-01-15'}
        if change=='unconfirmed':fact.status='candidate'
        if change=='file_tampered':(tmp_path/key).write_bytes(b'changed')
        if change=='local_only':db.get(Document,version.document_id).classification='local_only'
        if change=='cross_project':fact.project_id=uuid4()
        if change in ('file_tampered','local_only','cross_project'):
            with pytest.raises(HTTPException) as failure:
                adopted_equipment_table(db,p,[fact],[block],as_of='2026-01-14')
            expected='RESOURCE_INPUT_CHANGED' if change=='file_tampered' else 'RESOURCE_SCOPE_INVALID'
            assert failure.value.detail['code']==expected
        else:
            actual=adopted_equipment_table(db,p,[fact],[block],as_of='2026-01-14')
            if change=='none':assert actual['rows'][0]['原表数量']=='1' and actual['source_id']==bid
            else:assert actual is None
