"""JobManager 语义测试：队列/检查点/缓存/取消/恢复/部分失败。"""
from __future__ import annotations

import threading

from app import contract
from app.jobs import JobManager, JobRejected, QueueFull
from tests.conftest import FakeEngine, make_settings, wait_state


class BlockingEngine(FakeEngine):
    """run_page 挂在事件上，用于占住串行 worker。"""

    def __init__(self):
        super().__init__()
        self.block = threading.Event()

    def run_page(self, image_bytes, page_no, crop_dir=None):
        self.calls.append(page_no)
        self.block.wait(timeout=30)
        return contract.make_page_result(page_no, status="ok", text=f"第{page_no}页",
                                         page_meta={}, elapsed_ms=1)


class GateEngine(FakeEngine):
    """第 2 页起挂起不返回——模拟进程在页中途消失。"""

    def __init__(self):
        super().__init__()
        self.gate = threading.Event()

    def run_page(self, image_bytes, page_no, crop_dir=None):
        self.calls.append(page_no)
        if self.calls.count(2) >= 1:
            self.gate.wait(timeout=60)  # 测试结束也不放行，daemon 线程随之消亡
        return contract.make_page_result(page_no, status="ok", text=f"第{page_no}页",
                                         page_meta={}, elapsed_ms=1)


def make_manager(tmp_path, engine=None, **kw):
    settings = make_settings(tmp_path, **kw)
    engine = engine or FakeEngine()
    mgr = JobManager(settings, engine_factory=lambda mode, device, params: engine, warmup=False)
    mgr._render_page = lambda pdf, page_no: b"fake-image-bytes"
    mgr._pdf_page_count = staticmethod(lambda data: 3)
    mgr.start()
    return mgr, engine


def test_full_run_and_result(tmp_path, pdf_bytes):
    mgr, engine = make_manager(tmp_path)
    job_id = mgr.submit(pdf_bytes, "structured", None)
    state = wait_state(mgr, job_id, {"completed", "partial", "failed"})
    if state != "completed":
        p2 = mgr.result_pages(job_id)["pages"].get("2")
        print("PAGE2_ERROR:", p2 and p2.get("error"))
    assert state == "completed"
    record = mgr.get(job_id)
    assert record["progress"] == {"total": 3, "done": 3, "failed": 0}
    assert engine.calls == [1, 2, 3]
    pages = mgr.result_pages(job_id)["pages"]
    assert set(pages) == {"1", "2", "3"}
    assert pages["1"]["text"].startswith("第1页")
    assert contract.validate_page(pages["1"]) == []


def test_page_failure_gives_partial(tmp_path):
    mgr, engine = make_manager(tmp_path, FakeEngine(fail_pages={2}))
    job_id = mgr.submit(b"%PDF-1.4 x", "structured", None)
    assert wait_state(mgr, job_id, {"completed", "partial", "failed"}) == "partial"
    record = mgr.get(job_id)
    assert record["progress"] == {"total": 3, "done": 2, "failed": 1}
    assert record["failed_pages"] == {"2": "OCR_PAGE_ERROR"}


def test_contract_violation_marks_page_failed(tmp_path):
    mgr, _ = make_manager(tmp_path, FakeEngine(bad_pages={1}))
    job_id = mgr.submit(b"%PDF-1.4 x", "structured", None)
    assert wait_state(mgr, job_id, {"completed", "partial", "failed"}) == "partial"
    pages = mgr.result_pages(job_id)["pages"]
    assert pages["1"]["status"] == "failed"
    assert pages["1"]["error"]["code"] == "OCR_CONTRACT_VIOLATION"


def test_cache_hit_skips_engine(tmp_path):
    data = b"%PDF-1.4 same-content"
    mgr, engine = make_manager(tmp_path)
    job1 = mgr.submit(data, "structured", None)
    wait_state(mgr, job1, {"completed"})
    assert engine.calls == [1, 2, 3]

    job2 = mgr.submit(data, "structured", [1, 2])
    wait_state(mgr, job2, {"completed"})
    assert engine.calls == [1, 2, 3]  # 缓存命中，引擎零调用
    pages = mgr.result_pages(job2)["pages"]
    assert pages["1"]["cache_hit"] is True
    assert pages["2"]["cache_hit"] is True
    assert (mgr._job_dir(job2) / "artifacts" / "p2-b03.png").exists()  # 裁图从缓存拷回


def test_config_change_invalidates_cache(tmp_path):
    mgr, engine = make_manager(tmp_path)
    job1 = mgr.submit(b"%PDF-1.4 x", "structured", [1])
    wait_state(mgr, job1, {"completed"})
    fp1 = mgr.config_fingerprint("structured")
    assert mgr.result_pages(job1)["pages"]["1"]["cache_hit"] is False

    # 引擎版本变化 → 指纹变化 → 缓存失效重跑
    mgr._pkg_versions = {**mgr._pkg_versions, "paddleocr": "9.9.9"}
    assert mgr.config_fingerprint("structured") != fp1
    job2 = mgr.submit(b"%PDF-1.4 x", "structured", [1])
    wait_state(mgr, job2, {"completed"})
    assert engine.calls == [1, 1]


def test_checkpoint_resume_after_crash(tmp_path):
    """崩溃模拟：第 1 页检查点后第 2 页挂起 → 新 manager recover → 只补跑 2、3。"""
    mgr, engine = make_manager(tmp_path, GateEngine())
    job_id = mgr.submit(b"%PDF-1.4 x", "structured", [1, 2, 3])
    import time

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        record = mgr.get(job_id)
        if record and record["done_pages"] == [1]:
            break
        time.sleep(0.02)
    else:
        raise AssertionError("page 1 never checkpointed")
    mgr.stop()  # 模拟进程消失（旧线程挂在 gate 上不再前进）

    mgr2, engine2 = make_manager(tmp_path)
    assert wait_state(mgr2, job_id, {"completed"}) == "completed"
    assert sorted(engine2.calls) == [2, 3]  # 已检查点页未重跑
    assert mgr2.result_pages(job_id)["pages"]["1"]["text"] == "第1页"


def test_cancel_queued_job(tmp_path):
    mgr, engine = make_manager(tmp_path, BlockingEngine())
    j1 = mgr.submit(b"%PDF-1.4 x", "structured", [1])  # worker 占住
    j2 = mgr.submit(b"%PDF-1.4 x", "structured", [1])  # 排队
    wait_state(mgr, j1, {"running"})
    assert mgr.cancel(j2) is True
    assert wait_state(mgr, j2, {"cancelled"}) == "cancelled"
    engine.block.set()
    wait_state(mgr, j1, {"completed"})


def test_queue_full_rejects(tmp_path):
    mgr, engine = make_manager(tmp_path, BlockingEngine(), queue_depth=1)
    j1 = mgr.submit(b"%PDF-1.4 x", "structured", [1])
    # 等 worker 确实把 j1 弹出（running），消除时序竞态
    import time

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if mgr.get(j1)["state"] == "running":
            break
        time.sleep(0.02)
    else:
        raise AssertionError("worker never picked up j1")
    j2 = mgr.submit(b"%PDF-1.4 x", "structured", [1])  # queued(1/1)
    import pytest

    with pytest.raises(QueueFull):
        mgr.submit(b"%PDF-1.4 x", "structured", [1])  # 队列满
    engine.block.set()
    wait_state(mgr, j1, {"completed"})
    wait_state(mgr, j2, {"completed"})


def test_bad_requests(tmp_path):
    mgr, _ = make_manager(tmp_path)
    with __import__("pytest").raises(JobRejected):  # 非 PDF
        mgr.submit(b"PLAINTEXT", "structured", None)
    with __import__("pytest").raises(JobRejected):  # 页号越界
        mgr.submit(b"%PDF-1.4 x", "structured", [99])


def test_engine_unavailable_fails_job(tmp_path):
    from app.engine import EngineUnavailable

    class DeadEngine(FakeEngine):
        def warm_up(self):
            raise EngineUnavailable("no gpu")

    mgr, _ = make_manager(tmp_path, DeadEngine())
    job_id = mgr.submit(b"%PDF-1.4 x", "structured", [1])
    assert wait_state(mgr, job_id, {"failed"}) == "failed"
    assert mgr.get(job_id)["error"]["code"] == "OCR_ENGINE_UNAVAILABLE"


def test_engine_recovers_for_next_job(tmp_path):
    from app.engine import EngineUnavailable

    calls = {"n": 0}

    def flaky_factory(mode, device, params):
        calls["n"] += 1
        if calls["n"] == 1:
            raise EngineUnavailable("gpu busy")
        return FakeEngine()

    settings = make_settings(tmp_path)
    mgr = JobManager(settings, engine_factory=flaky_factory, warmup=False)
    mgr._render_page = lambda pdf, p: b"img"
    mgr._pdf_page_count = staticmethod(lambda data: 1)
    mgr.start()
    j1 = mgr.submit(b"%PDF-1.4 x", "structured", [1])
    wait_state(mgr, j1, {"failed"})
    j2 = mgr.submit(b"%PDF-1.4 x", "structured", [1])
    assert wait_state(mgr, j2, {"completed"}) == "completed"


def test_startup_warmup_makes_ready(tmp_path):
    """启动预热线程应在无任务时把引擎拉起（ready 门控）。"""
    engine = FakeEngine()
    settings = make_settings(tmp_path)
    mgr = JobManager(settings, engine_factory=lambda m, d, p: engine, warmup=True)
    mgr.start()
    import time

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not (mgr._engine and mgr._engine.loaded):
        time.sleep(0.05)
    assert mgr._engine is not None and mgr._engine.loaded
    assert engine.calls == []  # 预热不消耗任务
    mgr.stop()
