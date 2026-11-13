from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace as S
from uuid import UUID, uuid4
import json

import httpx
import pytest
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision, User
from app.llm import AnthropicCompatClient, LLMError
from app.services import generation_jobs as jobs, generation_runtime as runtime, skills, chapter_generation as cg


@pytest.fixture
def setup_job(as_alice, monkeypatch):
    pid = as_alice.post('/api/v1/projects', json={'name': '后台生成回归', 'engineering_type': 'river', 'service_stage': '勘察设计'}).json()['id']
    with SessionLocal() as db:
        p = db.get(__import__('app.models', fromlist=['Project']).Project, UUID(pid))
        c = Chapter(tenant_id=p.tenant_id, project_id=p.id, title='服务内容', level=1, order_no=1,
                    target_length=3200, status='draft', archived=False, section_key='content:1')
        f = Chapter(tenant_id=p.tenant_id, project_id=p.id, title='报价函', level=1, order_no=2,
                    target_length=0, status='draft', archived=False, section_key='format:1')
        db.add_all([c, f]); db.commit(); cid, fid = str(c.id), str(f.id)
    skill = skills.load_skill(root=Path(__file__).resolve().parents[1] / 'skill_candidates/20261111-service-deliverables-v162')
    monkeypatch.setattr(jobs.skills, 'try_load_skill', lambda **kw: (skill, None))
    scheduled = []
    monkeypatch.setattr(jobs.POOL, 'submit', lambda *args: scheduled.append(args))
    return pid, cid, fid, scheduled


def submit(client, pid, ids, key=None):
    return client.post(f'/api/v1/projects/{pid}/generation-jobs', json={'chapter_ids': ids, 'request_key': key or str(uuid4())})


def test_submission_is_quick_idempotent_and_polling_never_generates(as_alice, setup_job):
    pid, cid, fid, scheduled = setup_job
    key = str(uuid4())
    first = submit(as_alice, pid, [cid], key)
    assert first.status_code == 202 and first.json()['status'] == 'queued'
    second = submit(as_alice, pid, [cid], key)
    competing = submit(as_alice, pid, [fid])
    assert first.json()['id'] == second.json()['id'] == competing.json()['id']
    for _ in range(3):
        result = as_alice.get(f'/api/v1/projects/{pid}/generation-jobs/latest')
        assert result.status_code == 200 and result.json()['skill']['version'] == '1.6.2'
    assert len(scheduled) == 1
    with SessionLocal() as db:
        assert not db.query(ChapterRevision).filter_by(chapter_id=UUID(cid)).count()


def test_job_cross_project_and_nonmember_rejected(as_alice, as_carol, setup_job):
    pid, cid, fid, scheduled = setup_job
    job = submit(as_alice, pid, [cid]).json()
    assert as_carol.get(f'/api/v1/projects/{pid}/generation-jobs/{job["id"]}').status_code == 403
    assert submit(as_carol, pid, [cid]).status_code == 403
    other = as_alice.post('/api/v1/projects', json={'name': '另一个项目', 'engineering_type': 'river', 'service_stage': '初步设计'}).json()['id']
    with SessionLocal() as db:
        from app.models import Project
        p = db.get(Project, UUID(other))
        db.add(Chapter(tenant_id=p.tenant_id, project_id=p.id, title='服务内容', level=1, order_no=1,
                       status='draft', archived=False, section_key='content:1'))
        db.commit()
    assert as_alice.get(f'/api/v1/projects/{other}/generation-jobs/{job["id"]}').status_code == 403
    assert submit(as_alice, other, [cid]).status_code == 422


def test_runner_persists_stages_and_revision_and_skips_forms(as_alice, setup_job, monkeypatch):
    pid, cid, fid, scheduled = setup_job
    job = submit(as_alice, pid, [cid, fid]).json()
    called = []
    def generate(db, actor, chapter, **kw):
        called.append(str(chapter.id))
        runtime.progress('evidence_repair', block_ids=['b1'])
        with SessionLocal() as probe:
            assert probe.get(jobs.GenerationJob, UUID(job['id'])).progress['stage'] == 'evidence_repair'
        r = ChapterRevision(tenant_id=chapter.tenant_id, chapter_id=chapter.id, revision=1,
            content_json={'blocks': [{'id': 'b1', 'type': 'paragraph', 'text': '这是一份正常生成的草稿。'}]},
            input_snapshot={'generation_job_id': runtime.job_id(), 'skill_versions': {'water_design_v1': '1.6.2'},
                            'document_policy': {'target_length': 1200, 'length_bounds': [780, 1680]}},
            model='stub', status='draft', created_by=actor.id)
        db.add(r); db.commit(); db.refresh(r)
        return {'revision': cg.serialize_revision(r), 'warnings': []}
    monkeypatch.setattr(cg, 'generate_chapter', generate)
    jobs.run(UUID(job['id']))
    result = as_alice.get(f'/api/v1/projects/{pid}/generation-jobs/{job["id"]}').json()
    assert result['status'] == 'completed' and result['progress']['completed'] == 2
    assert [x['status'] for x in result['chapters']] == ['succeeded', 'skipped']
    assert called == [cid] and result['chapters'][0]['skill_version'] == '1.6.2'


def test_real_failure_code_survives_background_worker(as_alice, setup_job, monkeypatch):
    from app.errors import err
    pid, cid, fid, scheduled = setup_job
    job = submit(as_alice, pid, [cid, fid]).json()
    def generate(*a, **kw): raise err('SOURCE_CHANGED', '来源已更新，请复核。', 409)
    monkeypatch.setattr(cg, 'generate_chapter', generate)
    jobs.run(UUID(job['id']))
    result = as_alice.get(f'/api/v1/projects/{pid}/generation-jobs/{job["id"]}').json()
    assert result['status'] == 'completed'
    assert result['chapters'][0]['error_code'] == 'SOURCE_CHANGED'
    assert 'HTTPException' not in result['chapters'][0]['error']
    assert result['chapters'][1]['status'] == 'skipped'


def test_unknown_guidance_prevents_submission_without_model_call(as_alice, setup_job):
    pid, cid, fid, scheduled = setup_job
    with SessionLocal() as db:
        db.get(Chapter, UUID(cid)).title = '完全不支持的未知用途'; db.commit()
    response = submit(as_alice, pid, [cid])
    assert response.status_code == 422 and response.json()['code'] == 'SKILL_GUIDANCE_UNRESOLVED'
    assert response.json()['details']['skill_version'] == '1.6.2' and not scheduled


def test_recovery_preserves_committed_revision_without_repeating_model_call(as_alice, setup_job):
    pid, cid, fid, scheduled = setup_job
    job = submit(as_alice, pid, [cid, fid]).json()
    with SessionLocal() as db:
        row = db.get(jobs.GenerationJob, UUID(job['id'])); row.status = 'running'
        c = db.get(Chapter, UUID(cid))
        db.add(ChapterRevision(tenant_id=c.tenant_id, chapter_id=c.id, revision=1, content_json={'blocks': []},
            input_snapshot={'generation_job_id': job['id']}, model='stub', status='draft'))
        db.commit(); jobs.recover_interrupted(db)
    result = as_alice.get(f'/api/v1/projects/{pid}/generation-jobs/{job["id"]}').json()
    assert result['status'] == 'interrupted' and len(result['chapters']) == 1
    assert result['chapters'][0]['revision'] == 1 and len(scheduled) == 1
    assert submit(as_alice, pid, [fid]).json()['id'] != job['id']


def test_shared_repair_budget_and_context_isolation():
    events = []
    with runtime.scope(events.append, job_id='run-1'):
        assert runtime.claim_repair(['a']) and runtime.claim_repair(['a'])
        assert not runtime.claim_repair(['a'])
        assert all(runtime.claim_repair([str(i)]) for i in range(4))
        assert not runtime.claim_repair(['another'])
        runtime.progress('evidence_repair', block_ids=['a'])
    assert runtime.job_id() is None and events[0]['block_ids'] == ['a']
    with runtime.scope(): assert runtime.claim_repair(['a'])


def test_transport_retry_is_owned_by_client_and_has_total_deadline(monkeypatch):
    from app import llm
    client = AnthropicCompatClient(base_url='https://example.test', api_key='test', provider='openai', timeout=300)
    times = []
    def timeout(*a, **kw):
        times.append(kw['timeout']); raise httpx.ReadTimeout('timeout')
    monkeypatch.setattr(llm.httpx, 'post', timeout)
    monkeypatch.setattr(llm.time, 'sleep', lambda _: None)
    monkeypatch.setattr(llm.time, 'monotonic', iter([0, 0, 0, 300]).__next__)
    with pytest.raises(LLMError):
        cg._call_json(client, 'system', 'body', lambda x: None)
    assert times == [300, 60]  # no outer multiplier to six 300-second waits


@pytest.mark.parametrize('severity,status,accepted', [('minor', 'verified', True), ('major', 'found', False)])
def test_repair_accepts_verified_alias_diagnostic_but_rejects_real_claim_error(monkeypatch, severity, status, accepted):
    from app.services import chapter_repair
    from app.llm import LLMResult
    blocks = [{'id': 'b1', 'type': 'paragraph', 'text': '组织联合踏勘并复核专业接口。'}]
    def normalize(claims, *a, **kw):
        # Positional arguments: blocks, source_ids, fact_ids, issues.
        a[3].append({'code': 'CLAIM_SOURCE_FACT_ALIAS_RESOLVED' if accepted else 'CLAIM_MISSING_FACT',
                     'severity': severity, 'status': status})
        return []
    monkeypatch.setattr(cg, '_normalize_claims', normalize)
    class Client:
        def chat(self, *a, **kw):
            return LLMResult(text=json.dumps({'blocks': blocks, 'claims': []}), thinking='', model='stub',
                             input_tokens=1, output_tokens=1, raw={})
    result, _ = chapter_repair.repair_overview(Client(), blocks, [], [], [], set(), {},
        S(sources=[], public_alias={}), {}, issue_targets=['b1'])
    assert result['applied'] is accepted
    assert bool(result['remaining_block_ids']) is not accepted
