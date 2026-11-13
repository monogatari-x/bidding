"""D19/D20复核反例：来源撤销、内容版本、截止时点、证据预算与分节边界。"""
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.db import SessionLocal
from app.models import ChapterRevision, Project, PublicSource
from app.services import chapter_generation as cg, chapter_research as cr, research_tools as rt
from app.services import public_source_evidence as pe, public_research
from app.services.section_generation import generate_sections
from tests.test_d19_research import project, _seed_source
from tests.test_d8_chapters import _chapter, _req


def page(text='年平均气温13.3℃，平均降水1113.2毫米。' * 25, **kwargs):
    return {'url': 'https://www.gov.cn/review-' + uuid4().hex + '.html',
            'title': '区域气候', 'domain': 'www.gov.cn', 'text': text,
            'published_date': '2019-06-12', 'content_chars': len(text), **kwargs}


def save(db, pid, value):
    p = db.get(Project, UUID(pid))
    s = cr.upsert_public_source(db, tenant_id=p.tenant_id, project_id=p.id, chapter_id=None, page=value)
    ids = cr._store_blocks(db, p, s, value)
    assert ids
    return s, ids


def test_evidence_budget_keeps_requested_order_over_identical_page_numbers(project):
    with SessionLocal() as db:
        p = db.get(Project, UUID(project))
        ids = [public_research.store_source(db, p, title=f'证据-{i}', text=f'区块{i}资料')[0]
               for i in range(15)]
        wanted = list(reversed(ids))
        blocks, _ = cg._resolve_evidence(db, p.id, wanted)
        assert [str(b.id) for b in blocks] == wanted[:cg.MAX_EVIDENCE_BLOCKS]


def test_rejection_excludes_uuid_and_marks_used_revision_for_recheck(as_alice, project):
    rid = _req(project, '气候', status='confirmed', category='service')
    cid = _chapter(project, [rid], title='工程概况')
    with SessionLocal() as db:
        source, ids = save(db, project, page())
        revision = ChapterRevision(tenant_id=source.tenant_id, chapter_id=UUID(cid), revision=1,
            status='approved', source_state='checked', content_json={}, input_snapshot={'source_block_ids': ids})
        db.add(revision)
        db.commit()
        sid, revid = source.id, revision.id
    assert as_alice.post(f'/api/v1/public-sources/{sid}/reject', json={}).status_code == 200
    with SessionLocal() as db:
        assert not cr.research_blocks(db, UUID(project))
        assert not cg._resolve_evidence(db, UUID(project), ids)[0]
        rev = db.get(ChapterRevision, revid)
        assert rev.needs_recheck and rev.status == 'needs_review'


def test_new_body_resets_confirmation_metadata_and_retires_old_blocks(project):
    with SessionLocal() as db:
        p = db.get(Project, UUID(project))
        old = page(stat_year='2023')
        source, ids = save(db, project, old)
        source.status = 'confirmed'
        source.confirmed_by = uuid4()
        source.confirmed_at = datetime.now(timezone.utc)
        new = {**old, 'text': '气候资料更新13.4℃。', 'stat_year': '2025', 'published_date': '2026-01-01'}
        row = cr.upsert_public_source(db, tenant_id=p.tenant_id, project_id=p.id, chapter_id=None, page=new)
        assert row.status == 'candidate' and row.confirmed_by is None and row.confirmed_at is None
        assert row.excerpt == new['text'] and row.stat_year == '2025' and row.published_date == '2026-01-01'
        assert not cg._resolve_evidence(db, p.id, ids)[0]


def test_html_hash_change_alone_does_not_reset_confirmation(project):
    with SessionLocal() as db:
        p = db.get(Project, UUID(project))
        old = page(sha256='a'*64)
        source, _ = save(db, project, old)
        source.status = 'confirmed'
        same = cr.upsert_public_source(db, tenant_id=p.tenant_id, project_id=p.id, chapter_id=None,
                                      page={**old, 'sha256': 'b'*64})
        assert same.status == 'confirmed'


@pytest.mark.parametrize('published', ['2030-02-01', None])
def test_future_or_undated_page_cannot_enter_historical_evidence(project, monkeypatch, published):
    value = page(published_date=published)
    monkeypatch.setattr(rt, 'execute_tool', lambda *a, **kw: rt.ToolRun('fetch_url', True, value, 1, 600, ''))
    class Client:
        def chat_with_tools(self, *args, **kwargs):
            response = kwargs['on_tool_call']('fetch_url', {'url': value['url']})
            assert 'warning' in response
            return SimpleNamespace(rounds=1, stop_reason='end_turn', model='stub', input_tokens=0, output_tokens=0, text='')
    with SessionLocal() as db:
        p = db.get(Project, UUID(project))
        outcome = cr.run_research(db, p, SimpleNamespace(id=None, title='工程概况'), client=Client(), as_of='2026-01-14')
        assert not outcome.ok and not outcome.sources and outcome.gaps
        assert db.query(PublicSource).filter_by(project_id=p.id).count() == 0


def test_generic_project_prompt_has_no_yuexi_defaults():
    p = SimpleNamespace(name='广东某水库', engineering_type='reservoir', service_stage='实施')
    text = cr._research_prompt(p, SimpleNamespace(title='工程概况'), '2026-01-14')
    assert '广东某水库' in text and '2026-01-14' in text
    assert all(s not in text for s in ('越西', 'scyx.gov.cn', '凉山'))


def test_aliases_not_in_final_budget_are_not_advertised():
    item = {'id': str(uuid4()), 'block_ids': ['cut-off'], 'url': 'https://www.gov.cn/x'}
    out = cr.ResearchOutcome(triggered=True, ok=True, sources=[item])
    cr.restrict_to_evidence(out, {'other'})
    assert not out.public_alias and not item['citable']
    assert '不可用' in out.prompt_section


@pytest.mark.parametrize('blocks,claims', [
    ([{'id': 'b1', 'type': 'heading', 'level': 2, 'text': '区域背景'},
      {'id': 'b2', 'type': 'heading', 'level': 2, 'text': '工程概况'}], []),
])
def test_overview_rejects_duplicate_scope(blocks, claims):
    def call(client, system, prompt, validator, **kw):
        data = {'blocks': blocks, 'claims': claims}
        validator(data)
        return data, {}
    with pytest.raises(ValueError):
        generate_sections(call, SimpleNamespace(model='stub'), 's', 'p',
            [{'title': '区域背景', 'strict_structure': True, 'content_kind': 'project_background'}], lambda d: None)


def test_cross_project_source_link_is_rejected(project):
    with SessionLocal() as db:
        source, ids = save(db, project, page())
        other = Project(tenant_id=source.tenant_id, owner_id=uuid4(), name='其他项目',
                        engineering_type='river', service_stage='实施')
        db.add(other)
        db.flush()
        wrong = cr.upsert_public_source(db, tenant_id=other.tenant_id, project_id=other.id,
                                       chapter_id=None, page=page())
        with pytest.raises(ValueError):
            pe.register_blocks(db, wrong, ids)


def test_raw_block_uuid_still_records_public_source_citation():
    sid, bid = str(uuid4()), str(uuid4())
    data = {'claims': [{'block_id': 'b1', 'source_ids': [bid]}]}
    cg._expand_public_aliases(data, {f'public:{sid}': [bid]})
    assert data['claims'][0]['public_source_ids'] == [f'public:{sid}']


def test_known_public_uuid_is_resolved_without_accepting_unknown_uuid():
    sid, bid, unknown = str(uuid4()), str(uuid4()), str(uuid4())
    data = {'claims': [{'block_id': 'b1', 'source_ids': [sid, unknown]}]}
    cg._expand_public_aliases(data, {f'public:{sid}': [bid]})
    assert data['claims'][0]['source_ids'] == [bid, unknown]
    assert data['claims'][0]['public_source_ids'] == [f'public:{sid}']


def test_same_county_project_news_is_not_regional_evidence(project):
    with SessionLocal() as db:
        source, ids = save(db, project, page(title='某县河道综合治理工程“激战”正酣'))
        assert not cg._resolve_evidence(db, UUID(project), ids)[0]
        assert not cr.research_blocks(db, UUID(project))
    assert not pe.is_project_news('某县工程地质与区域地形资料')


def test_recent_cache_still_requires_project_version_status_and_cutoff(project):
    with SessionLocal() as db:
        p = db.get(Project, UUID(project))
        value = page(text='本县地处山区，地势南高北低。年平均气温13.3℃，地区生产总值20亿元。',
                     published_date='2025-01-01')
        source, ids = save(db, project, value)
        cached = cr.reuse_recent_sources(db, p, '2026-01-14')
        assert cached and cached.cache_reused and cached.public_alias
        assert cached.sources[0]['id'] == str(source.id)
        assert cr.reuse_recent_sources(db, p, '2024-12-31') is None
        source.status = 'rejected'
        db.flush()
        assert cr.reuse_recent_sources(db, p, '2026-01-14') is None
        source.status = 'candidate'
        source.content_sha256 = 'changed'
        db.flush()
        assert cr.reuse_recent_sources(db, p, '2026-01-14') is None


def test_recent_cache_expires(project):
    with SessionLocal() as db:
        p = db.get(Project, UUID(project))
        source, ids = save(db, project, page(text='本县地处山区，地形起伏。年平均气温13.3℃，地区生产总值20亿元。'))
        source.fetched_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
        db.flush()
        assert cr.reuse_recent_sources(db, p, '2026-01-14') is None


def test_method_claim_is_not_a_fake_citation_and_does_not_allow_numbers():
    block = {'id': 'b1', 'type': 'paragraph', 'text': '我单位拟分段核实。'}
    issues = []
    claims = cg._normalize_claims([{'id': 'c1', 'block_id': 'b1', 'quote': block['text'],
        'claim_type': 'proposed_method', 'quote_type': 'paraphrase', 'source_ids': [], 'fact_refs': []}],
        [block], set(), set(), issues)
    assert not claims and not issues
    assert not cg._sanitize_numbers([block], claims, [], [], set(), [], [])


def test_numeric_method_claim_is_preserved_until_unsupported_number_audit():
    block = {'id': 'b1', 'type': 'paragraph', 'text': '拟安排99天。'}
    issues = []
    claims = cg._normalize_claims([{'id': 'c1', 'block_id': 'b1', 'quote': block['text'],
        'claim_type': 'proposed_method', 'quote_type': 'verbatim', 'source_ids': [], 'fact_refs': []}],
        [block], set(), set(), issues)
    assert len(claims) == 1 and not issues
    assert cg._sanitize_numbers([block], claims, [], [], set(), [], [])
    assert '99' not in block['text']


def test_repeated_terminal_punctuation_cleanup_preserves_factual_values():
    blocks = [{'id': 'b1', 'type': 'paragraph', 'text': '期限30日。。降雨1113.2毫米！！'}]
    cg._normalize_terminal_punctuation(blocks)
    assert blocks[0]['text'] == '期限30日。降雨1113.2毫米！'


def test_explicit_cutoff_cannot_extend_tender_deadline():
    from zoneinfo import ZoneInfo
    p = SimpleNamespace(deadline_at=datetime(2026, 1, 14, 9, 30, tzinfo=ZoneInfo('Asia/Shanghai')))
    assert cr.effective_cutoff(p, '2026-08-01') == '2026-01-14'


def test_personnel_chapter_uses_query_but_does_not_assume_availability(project, monkeypatch):
    from app.models import User
    from app.services import personnel
    from app.seed import USER_ADMIN
    seen = []
    def query(db, user, **kw):
        seen.append(user.tenant_id)
        return {'total': 1, 'items': [{'id': str(uuid4()), 'name': '候选甲', 'education': '本科', 'title': '工程师',
            'specialties': ['水文'], 'certificates': [], 'availability': 'unknown',
            'verification_status': 'candidate', 'usable_for_assignment': False,
            'attributes': {}, 'sources': [{'sha256': 'a'*64, 'table_index': 1}],
            'assignments': [], 'cautions': ['当前投入状态待确认']} ]}
    monkeypatch.setattr(personnel, 'query_for_ai', query)
    with SessionLocal() as db:
        p = db.get(Project, UUID(project))
        user = db.get(User, USER_ADMIN)
        result = personnel.chapter_candidates(db, user, p, SimpleNamespace(title='拟投入的勘察设计人员'))
        assert seen == [user.tenant_id] and result['person_ids']
        assert result['items'][0]['usable_for_assignment'] is False
        assert '不是本项目已确认投入名单' in result['prompt']
        assert cg._resolve_evidence(db, p.id, result['block_ids'])[0]


@pytest.mark.parametrize('correct_source,unclaimed', [(True, False), (False, False), (True, True)])
def test_targeted_model_repair_keeps_per_block_evidence_validation(correct_source, unclaimed, monkeypatch):
    import json
    from app.llm import LLMResult
    from app.services.chapter_repair import repair_overview
    s1, s2 = str(uuid4()), str(uuid4())
    evidence = [SimpleNamespace(id=UUID(s1), text='年平均气温13.3℃。'),
                SimpleNamespace(id=UUID(s2), text='年降雨量1113.2毫米。')]
    blocks = [{'id': 'b1', 'type': 'paragraph', 'text': '年平均气温13.3℃。'}]
    claims = [] if unclaimed else [{'id': 'old', 'block_id': 'b1', 'source_ids': [s2], 'fact_refs': []}]
    seen = []
    class Client:
        def chat(self, *a, **kw):
            seen.append(True)
            output = {'blocks': blocks, 'claims': [{'id': 'fixed', 'block_id': 'b1',
                'quote': blocks[0]['text'], 'quote_type': 'paraphrase', 'claim_type': 'regional_background',
                'source_ids': [s1 if correct_source else s2], 'fact_refs': []}]}
            return LLMResult(text=json.dumps(output, ensure_ascii=False), thinking='', model='stub',
                             input_tokens=1, output_tokens=1, raw={})
    monkeypatch.setattr(cg.time, 'sleep', lambda _: None)
    result, usage = repair_overview(Client(), blocks, claims, [], evidence, {'13.3', '1113.2'}, {},
                                     cr.ResearchOutcome(), {s1: '气候', s2: '降雨'})
    assert result['applied'] is correct_source
    assert claims[0]['source_ids'] == [s1 if correct_source else s2]
    # Recovery no longer adds an inner rewrite on a failed evidence batch;
    # incorrect source bindings must still be rejected on that single attempt.
    assert len(seen) == 1
