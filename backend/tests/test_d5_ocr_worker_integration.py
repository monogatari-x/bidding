"""D 包集成测试：OCR 走 ocr-worker（异步作业）——结构化落库/部分失败/不可用/超时/默认关。

worker HTTP 全部 monkeypatch（ocr_client 不发真实请求）；真 GPU 链路由挑战集闭环验证。
"""
from uuid import UUID

import pytest

from app.config import settings
from app.db import SessionLocal
from app.models import DocumentVersion, ParseRun, ProcessingTask, SourceBlock
from app.services import ocr_client, processing
from tests.test_d2b_ocr_and_role import PDF_A, _make_pdf, _upload

SCAN_PDF = _make_pdf([None, "mixed pdf keeps text page"])  # p1 无文字层→OCR，p2 文字层正常


@pytest.fixture()
def scan_version(as_alice, monkeypatch):
    """项目 + 含 1 个扫描页的版本 + 已完成文字层解析（review_page_nos=[1]）。"""
    monkeypatch.setattr(processing.POOL, 'submit', lambda *a: None)
    pid = as_alice.post('/api/v1/projects', json={'name': 'D5 worker 集成', 'engineering_type': 'river',
                                                   'service_stage': '初设'}).json()['id']
    v = _upload(as_alice, pid, SCAN_PDF, classification='public').json()['latest_version']['id']
    r = as_alice.post(f'/api/v1/document-versions/{v}/parse')
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        base = db.query(ParseRun).filter(ParseRun.document_version_id == UUID(v),
                                         ParseRun.parser_id == 'pypdf-textlayer').first()
        assert base.review_page_nos == [1]
    return pid, v


def _worker_page(no=1, status='ok', text='OCR 识别的权威引用文本 3.3.2。'):
    page = {'page_no': no, 'status': status, 'text': '' if status != 'ok' else text,
            'elapsed_ms': 800, 'cache_hit': False, 'char_count': len(text)}
    if status == 'ok':
        page.update({'markdown': '# 第%d页\n\n%s' % (no, text),
                     'html_tables': {'table_1': '<table><tbody><tr><td>标准名称</td><td>分值</td></tr></tbody></table>'},
                     'blocks': [{'block_id': 'p%d-b00' % no, 'type': 'text', 'text': text, 'reading_order': 0},
                                {'block_id': 'p%d-b01' % no, 'type': 'table', 'table_ref': 'table_1',
                                 'cells': [{'row': 0, 'col': 0, 'text': '标准名称'}], 'reading_order': 1}]})
    else:
        page['error'] = {'code': 'OCR_PAGE_ERROR', 'message': 'boom'}
    return page


def _fake_worker(monkeypatch, *, state='completed', pages=None, submit_error=None,
                 never_terminal=False):
    calls = {'submit': [], 'cancel': []}

    def _submit(pdf_bytes, page_list, mode=None):
        calls['submit'].append(list(page_list))
        if submit_error:
            raise submit_error
        return 'job-1'

    record = {'job_id': 'job-1', 'state': 'running', 'mode': 'structured',
              'progress': {'total': len(pages or []), 'done': 0, 'failed': 0}, 'error': None}
    done_state = {'completed': dict(record, state='completed'),
                  'partial': dict(record, state='partial'),
                  'failed': dict(record, state='failed', error={'code': 'OCR_ENGINE_UNAVAILABLE', 'message': 'x'})}

    def _get_job(job_id):
        return {'running': record, **done_state}[state if not never_terminal else 'running']

    def _result(job_id):
        return {str(p['page_no']): p for p in (pages or [])}

    monkeypatch.setattr(ocr_client, 'submit', _submit)
    monkeypatch.setattr(ocr_client, 'get_job', _get_job)
    monkeypatch.setattr(ocr_client, 'result_pages', _result)
    monkeypatch.setattr(ocr_client, 'cancel', lambda j: calls['cancel'].append(j))
    return calls


def _start_ocr(as_alice, pid, vid):
    r = as_alice.post(f'/api/v1/document-versions/{vid}/ocr-task')
    assert r.status_code == 202, r.text
    return r.json()['id']


def test_worker_success_stores_structured_blocks(as_alice, scan_version, monkeypatch):
    pid, vid = scan_version
    monkeypatch.setattr(settings, 'ocr_worker_url', 'http://worker-test')
    _fake_worker(monkeypatch, state='completed', pages=[_worker_page(1)])
    task_id = _start_ocr(as_alice, pid, vid)
    processing.run(UUID(task_id))

    with SessionLocal() as db:
        task = db.get(ProcessingTask, UUID(task_id))
        assert task.status == 'succeeded', task.error
        block = db.query(SourceBlock).filter(SourceBlock.document_version_id == UUID(vid),
                                             SourceBlock.block_type == 'ocr_page').one()
        assert block.text.startswith('OCR 识别的权威引用文本')
        assert block.markdown.startswith('# 第1页')
        assert '标准名称' in block.html_tables['table_1']
        assert block.blocks_json[1]['type'] == 'table'
        assert block.extraction_quality == 'ocr_structured'
        run = db.query(ParseRun).filter(ParseRun.document_version_id == UUID(vid),
                                        ParseRun.parser_id == 'ocr-worker').one()
        assert run.status == 'succeeded' and run.review_page_nos == []
        assert run.parsed_pages == 1
        # 抽取输入按页取 ocr_page 覆盖文字层
        pages = processing.inputs(db, UUID(pid))
        assert any(p['text'].startswith('OCR 识别') for p in pages)


def test_worker_partial_failure_keeps_done_pages(as_alice, scan_version, monkeypatch):
    pid, vid = scan_version
    monkeypatch.setattr(settings, 'ocr_worker_url', 'http://worker-test')
    # 造出 2 个待识别页：把文字层 run 的复核页扩为 [1,2]（p2 也有文字，测试简化）
    with SessionLocal() as db:
        base = db.query(ParseRun).filter(ParseRun.document_version_id == UUID(vid),
                                         ParseRun.parser_id == 'pypdf-textlayer').first()
        base.review_page_nos = [1, 2]
        db.commit()
    _fake_worker(monkeypatch, state='partial', pages=[_worker_page(1), _worker_page(2, status='failed')])
    task_id = _start_ocr(as_alice, pid, vid)
    processing.run(UUID(task_id))

    with SessionLocal() as db:
        task = db.get(ProcessingTask, UUID(task_id))
        assert task.status == 'failed' and 'OCR_INCOMPLETE' in (task.error or '')
        blocks = db.query(SourceBlock).filter(SourceBlock.document_version_id == UUID(vid),
                                              SourceBlock.block_type == 'ocr_page').all()
        assert [b.page_no for b in blocks] == [1]  # 失败页不落块，成功页保留
        run = db.query(ParseRun).filter(ParseRun.document_version_id == UUID(vid),
                                        ParseRun.parser_id == 'ocr-worker').one()
        assert run.status == 'needs_review' and run.failed_pages == 1
        assert run.review_page_nos == [2]


def test_worker_unavailable_fails_fast_without_blocks(as_alice, scan_version, monkeypatch):
    pid, vid = scan_version
    monkeypatch.setattr(settings, 'ocr_worker_url', 'http://worker-test')
    _fake_worker(monkeypatch, submit_error=ocr_client.OcrWorkerError('OCR_WORKER_UNAVAILABLE', 'conn refused'))
    task_id = _start_ocr(as_alice, pid, vid)
    processing.run(UUID(task_id))
    with SessionLocal() as db:
        task = db.get(ProcessingTask, UUID(task_id))
        assert task.status == 'failed' and 'OCR_WORKER_UNAVAILABLE' in (task.error or '')
        assert db.query(SourceBlock).filter(SourceBlock.document_version_id == UUID(vid),
                                            SourceBlock.block_type == 'ocr_page').count() == 0
        run = db.query(ParseRun).filter(ParseRun.document_version_id == UUID(vid),
                                        ParseRun.parser_id == 'ocr-worker').one()
        assert run.errors[0]['code'] == 'OCR_WORKER_UNAVAILABLE'


def test_worker_timeout_cancels_job(as_alice, scan_version, monkeypatch):
    pid, vid = scan_version
    monkeypatch.setattr(settings, 'ocr_worker_url', 'http://worker-test')
    monkeypatch.setattr(settings, 'ocr_worker_timeout_seconds', 0.3)
    calls = _fake_worker(monkeypatch, never_terminal=True, pages=[_worker_page(1)])
    task_id = _start_ocr(as_alice, pid, vid)
    processing.run(UUID(task_id))
    with SessionLocal() as db:
        task = db.get(ProcessingTask, UUID(task_id))
        assert task.status == 'failed' and 'OCR_TIMEOUT' in (task.error or '')
    assert calls['cancel'] == ['job-1']


def test_worker_disabled_by_default_keeps_legacy_dispatch(scan_version, monkeypatch):
    """开关默认关：run_ocr 不得进入 worker 路径（保持生产行为不变）。"""
    pid, vid = scan_version
    monkeypatch.setattr(settings, 'ocr_worker_url', '')
    import app.services.processing as proc
    def _no_worker(db, task):
        raise AssertionError('worker path must not run when url empty')
    monkeypatch.setattr(proc, 'run_ocr_worker', _no_worker)
    task = type('T', (), {})()
    task.document_version_id = UUID(vid)
    with pytest.raises(Exception) as ei:
        proc.run_ocr(object(), task)  # 无 db 也能证明分派：进入 legacy 后在 remaining_pages 处失败
    assert 'worker path' not in str(ei.value)
