import json
from types import SimpleNamespace
from uuid import UUID
import pytest
from app.db import SessionLocal
from app.models import ProcessingTask, User, RequirementRevision, FactRevision
from app.services import processing
from tests.test_d2b_ocr_and_role import PDF_A, _upload
from tests.test_d2b_ocr_and_role import _make_pdf


@pytest.fixture
def setup(as_alice, monkeypatch):
    calls = []
    monkeypatch.setattr(processing.POOL, 'submit', lambda *args: calls.append(args))
    p = as_alice.post('/api/v1/projects', json={'name': '资料任务测试', 'engineering_type': 'river', 'service_stage': '初设'}).json()['id']
    v = _upload(as_alice, p, PDF_A, classification='public').json()['latest_version']['id']
    as_alice.post(f'/api/v1/document-versions/{v}/parse')
    return p, v, calls


def test_duplicate_and_project_isolation(as_alice, as_bob, setup):
    p, v, calls = setup
    a = as_alice.post(f'/api/v1/projects/{p}/extract')
    assert a.status_code == 202, a.text
    b = as_alice.post(f'/api/v1/projects/{p}/extract')
    assert a.json()['id'] == b.json()['id'] and len(calls) == 1
    c = as_alice.post(f'/api/v1/document-versions/{v}/ocr-task')
    assert c.json()['id'] == a.json()['id'] and len(calls) == 1
    assert as_bob.get(f'/api/v1/projects/{p}/processing-tasks').status_code == 403
    assert as_bob.post(f'/api/v1/projects/{p}/extract').status_code == 403


def test_classifier_blocks_external_call(as_alice, setup, monkeypatch):
    p, v, calls = setup
    from app.models import DocumentVersion, Document
    with SessionLocal() as db:
        d = db.get(Document, db.get(DocumentVersion, UUID(v)).document_id)
        d.classification = 'local_only'; db.commit()
    r = as_alice.post(f'/api/v1/projects/{p}/extract')
    assert r.status_code == 409 and not calls


def test_window_commit_and_repeat_no_model(as_alice, setup, monkeypatch):
    p, v, calls = setup
    task = as_alice.post(f'/api/v1/projects/{p}/extract').json()
    with SessionLocal() as db:
        pages = processing.inputs(db, UUID(p))
    text = pages[0]['text'].strip()
    body = {'requirements': [{'page':1,'quote':text,'category':'service','mandatory':True}],
        'facts': [{'page':1,'quote':text,'key':'project_scale','value':text,'object_label':'测试规模'}]}
    model_calls = []
    class Fake:
        def chat(self, *args, **kwargs):
            model_calls.append(1)
            return SimpleNamespace(text=json.dumps(body), model='deepseek-v4.1-flash', raw={}, input_tokens=10, output_tokens=20)
    monkeypatch.setattr(processing, 'AnthropicCompatClient', Fake)
    processing.run(UUID(task['id']))
    status = as_alice.get(f'/api/v1/projects/{p}/processing-tasks').json()[0]
    assert status['status'] == 'succeeded', status
    assert status['progress']['done'] == 1
    assert status['progress']['requirements'] == status['progress']['facts'] == 1
    same = as_alice.post(f'/api/v1/projects/{p}/extract').json()
    assert same['id'] == task['id'] and same['started'] is False
    assert len(model_calls) == 1 and len(calls) == 1
    monkeypatch.setattr(processing, 'PROMPT', processing.PROMPT + '\n更新提取规则')
    reused = as_alice.post(f'/api/v1/projects/{p}/extract').json()
    assert reused['id'] == task['id'] and reused['started'] is False and len(calls) == 1


def test_rejects_ungrounded_quotes_and_values(as_alice, setup):
    p, v, _ = setup
    with SessionLocal() as db:
        pages = processing.inputs(db, UUID(p))
        task = SimpleNamespace(tenant_id=db.query(User).filter(User.account=='alice').one().tenant_id, project_id=UUID(p), created_by=None)
        data = {'requirements':[{'page':1,'quote':'不存在的条款','category':'service'}],
            'facts':[{'page':1,'quote':pages[0]['text'].strip(),'key':'service_duration','value':'99999'}]}
        result = processing.store_items(db, task, pages, data)
        assert result == {'requirements':0,'facts':0,'rejected':2}


def test_restart_unknown_does_not_resend(as_alice, setup, monkeypatch):
    p, v, calls = setup
    first = as_alice.post(f'/api/v1/projects/{p}/extract').json()
    with SessionLocal() as db:
        processing.recover_interrupted(db)
    again = as_alice.post(f'/api/v1/projects/{p}/extract').json()
    assert again['status'] == 'unknown' and len(calls) == 1
    monkeypatch.setattr(processing, 'owner_alive', lambda _: True)
    assert as_alice.post(f"/api/v1/processing-tasks/{first['id']}/resolve").status_code == 409
    monkeypatch.setattr(processing, 'owner_alive', lambda _: False)
    assert as_alice.post(f"/api/v1/processing-tasks/{first['id']}/resolve").status_code == 200


def test_failure_keeps_completed_windows(as_alice, setup, monkeypatch):
    p, _, calls = setup
    first = as_alice.post(f'/api/v1/projects/{p}/extract').json()
    def fail(db, task):
        processing.update_progress(db, task, completed=['saved-window'], stage='第1批', done=1)
        db.commit()
        raise RuntimeError('INPUT_CHANGED')
    monkeypatch.setattr(processing, 'run_extraction', fail)
    processing.run(UUID(first['id']))
    task = as_alice.get(f'/api/v1/projects/{p}/processing-tasks').json()[0]
    assert task['status'] == 'failed' and task['progress']['completed'] == ['saved-window']
    assert task['progress']['failed_stage'] == '第1批'


def test_network_failure_reports_safe_reason_and_keeps_checkpoint(as_alice, setup, monkeypatch):
    from app.llm import LLMError
    p, _, _ = setup
    first = as_alice.post(f'/api/v1/projects/{p}/extract').json()
    def fail(db, task):
        processing.update_progress(db, task, completed=['saved-window'], stage='抽取第1—25页', done=1)
        db.commit()
        raise LLMError('LLM_NETWORK_ERROR', 'private-url-secret', network_reason='tls')
    monkeypatch.setattr(processing, 'run_extraction', fail)
    processing.run(UUID(first['id']))
    task = as_alice.get(f'/api/v1/projects/{p}/processing-tasks').json()[0]
    assert task['status'] == 'failed'
    assert task['progress']['completed'] == ['saved-window']
    assert task['progress']['network_reason'] == 'tls'
    assert 'TLS' in task['error'] and 'private' not in task['error']


def test_ocr_partial_commit_retries_only_missing_pages(as_alice, setup, monkeypatch):
    p, _, calls = setup
    v = _upload(as_alice, p, _make_pdf([None, None]), filename='scan.pdf', classification='public').json()['latest_version']['id']
    as_alice.post(f'/api/v1/document-versions/{v}/parse')
    commands = []
    class FakeProcess:
        def __init__(self, command, **kwargs):
            from pathlib import Path
            commands.append(command)
            self.returncode = 0
            self.pid = 999
            pages = command[4:]
            data = {n: {'text': '识别原文' + n, 'error': 'TEST_PAGE_FAILED' if len(commands) == 1 and n == '2' else None} for n in pages}
            Path(command[3]).write_text(json.dumps({'pages': data}), encoding='utf8')
        def poll(self): return self.returncode
    monkeypatch.setattr(processing.subprocess, 'Popen', FakeProcess)
    first = as_alice.post(f'/api/v1/document-versions/{v}/ocr-task').json()
    duplicate = as_alice.post(f'/api/v1/document-versions/{v}/ocr').json()
    assert duplicate['id'] == first['id']
    processing.run(UUID(first['id']))
    with SessionLocal() as db:
        assert processing.remaining_pages(db, UUID(v)) == [2]
    second = as_alice.post(f'/api/v1/document-versions/{v}/ocr-task').json()
    processing.run(UUID(second['id']))
    assert commands[-1][4:] == ['2']
    with SessionLocal() as db:
        assert processing.remaining_pages(db, UUID(v)) == []
        assert db.get(ProcessingTask, UUID(second['id'])).status == 'succeeded'


@pytest.mark.parametrize('key,value,quote', [
    ('tender_no', '示例工程', '项目名称：示例工程'),
    ('bid_deadline', '10 日', '投标截止前10日通知'),
    ('bid_bond_amount', '5%', '履约保证金为合同金额5%'),
    ('service_duration', '日历天', '勘察设计工期： 日历天'),
    ('embankment_length', '9.584', '新建护岸9.584km'),
])
def test_fact_semantics_reject_wrong_field(key, value, quote):
    assert processing.fact_semantic_issue(key, value, quote)
