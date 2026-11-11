"""作业管理：单 GPU 串行队列、按页检查点、内容寻址缓存、取消与崩溃恢复。

语义（依据计划书 §4 与 GPT 复核 §3）：
- 一个常驻引擎进程；任务串行执行，队列有界（满则拒绝提交，不无限排队）；
- 每页落盘即检查点：进程崩溃后重启，done 页不重跑（缓存/检查点命中）；
- 缓存键 = (mode, 文件 sha256, 配置指纹, 页号)；配置或引擎版本变化 → 新缓存路径，不覆盖旧结果；
- 取消在页间生效，已完成页保留；
- 页级失败不拖垮整单：最终状态 completed / partial / failed 三态如实上报。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Callable

from . import contract
from .config import Settings
from .engine import EngineUnavailable, engine_versions


class QueueFull(Exception):
    pass


class JobRejected(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _atomic_write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class JobManager:
    def __init__(self, settings: Settings, engine_factory: Callable | None = None,
                 warmup: bool = True) -> None:
        self.settings = settings
        settings.jobs_dir.mkdir(parents=True, exist_ok=True)
        settings.cache_dir.mkdir(parents=True, exist_ok=True)
        self._engine_factory = engine_factory or self._default_engine_factory
        self._jobs: dict[str, dict[str, Any]] = {}
        self._queue: deque[str] = deque()
        self._lock = threading.RLock()
        self._cancel: set[str] = set()
        self._engine: Any = None
        self._engine_mode: str | None = None
        self._engine_lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._warmup_enabled = warmup
        self._thread: threading.Thread | None = None
        self._pkg_versions = engine_versions()

    # ---- 生命周期 ----
    def start(self) -> None:
        self.recover()
        self._thread = threading.Thread(target=self._loop, name="ocr-worker", daemon=True)
        self._thread.start()
        # 启动预热：ready 才接任务；失败退避重试（GPU 暂被占用等场景）
        if self._warmup_enabled:
            threading.Thread(target=self._warmup_loop, name="ocr-warmup", daemon=True).start()

    def _warmup_loop(self) -> None:
        while not self._stop.is_set():
            engine = self._engine
            if engine is not None and engine.mode == "structured" and engine.loaded:
                return
            try:
                self._ensure_engine("structured", self._params_for("structured"))
                return
            except Exception:
                time.sleep(15)

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    # ---- 提交 ----
    def submit(self, data: bytes, mode: str, pages: list[int] | None) -> str:
        if data[:5] != b"%PDF-":
            raise JobRejected("OCR_BAD_REQUEST", "不是 PDF 文件")
        max_bytes = self.settings.max_upload_mb * 1024 * 1024
        if len(data) > max_bytes:
            raise JobRejected("OCR_TOO_LARGE", f"超过大小限制 {self.settings.max_upload_mb}MB")
        with self._lock:
            if len(self._queue) >= self.settings.queue_depth:
                raise QueueFull()
            job_id = uuid.uuid4().hex[:12]
            job_dir = self._job_dir(job_id)
            (job_dir / "pages").mkdir(parents=True)
            (job_dir / "artifacts").mkdir(parents=True)
            (job_dir / "input.pdf").write_bytes(data)
            total = self._pdf_page_count(data)
            if pages is None:
                pages = list(range(1, total + 1))
            bad = [p for p in pages if p < 1 or p > total]
            if bad:
                raise JobRejected("OCR_BAD_REQUEST", f"页号超出范围: {bad[:5]}")
            if len(pages) > self.settings.max_pages_per_job:
                raise JobRejected("OCR_TOO_MANY_PAGES", f"超过单任务页数限制 {self.settings.max_pages_per_job}")
            record = {
                "job_id": job_id,
                "state": "queued",
                "mode": mode,
                "pages_requested": sorted(set(pages)),
                "input": {"sha256": _sha256_bytes(data), "size_bytes": len(data), "pages_total": total},
                "created_at": _now(),
                "started_at": None,
                "finished_at": None,
                "progress": {"total": len(pages), "done": 0, "failed": 0},
                "done_pages": [],
                "failed_pages": {},
                "error": None,
                "cancel_requested": False,
            }
            self._jobs[job_id] = record
            _atomic_write_json(job_dir / "job.json", record)
            self._queue.append(job_id)
            self._wake.set()
            return job_id

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return False
            if record["state"] in ("queued", "loading", "running"):
                record["cancel_requested"] = True
                self._cancel.add(job_id)
                if job_id in self._queue:
                    self._queue.remove(job_id)
                    self._finish(job_id, "cancelled")
                self._wake.set()
                return True
            return False

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            record = self._jobs.get(job_id)
            return json.loads(json.dumps(record)) if record else None

    def list_jobs(self) -> list[dict]:
        with self._lock:
            return [self._summary(r) for r in sorted(self._jobs.values(), key=lambda x: x["created_at"], reverse=True)]

    def result_pages(self, job_id: str) -> dict | None:
        """读取已落盘的页结果（含运行中的部分结果）。"""
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return None
        pages: dict[str, Any] = {}
        for path in sorted(self._job_dir(job_id).glob("pages/*.json")):
            pages[path.stem] = json.loads(path.read_text(encoding="utf-8"))
        return {"job_id": job_id, "schema_version": contract.SCHEMA_VERSION, "pages": pages}

    # ---- 崩溃恢复 ----
    def recover(self) -> int:
        """扫描任务目录：未完结任务重新排队（done 页经检查点跳过）。返回恢复数。"""
        n = 0
        for job_dir in sorted(self.settings.jobs_dir.glob("*/job.json")):
            try:
                record = json.loads(job_dir.parent.joinpath("job.json").read_text(encoding="utf-8"))
            except Exception:
                continue
            job_id = record.get("job_id")
            if not job_id or record.get("state") not in ("queued", "loading", "running"):
                continue
            record["state"] = "queued"
            record["error"] = None
            self._jobs[job_id] = record
            with self._lock:
                self._queue.append(job_id)
            _atomic_write_json(self._job_dir(job_id) / "job.json", record)
            n += 1
        return n

    # ---- 引擎 ----
    def _default_engine_factory(self, mode: str, device: str, params: dict):
        from .engine import create_engine

        return create_engine(mode, device, params)

    def _ensure_engine(self, mode: str, params: dict) -> None:
        with self._engine_lock:
            if self._engine is not None and self._engine_mode == mode and self._engine.loaded:
                return
            self._engine = self._engine_factory(mode, self.settings.device, params)
            self._engine_mode = mode
            self._engine.warm_up()

    def config_fingerprint(self, mode: str) -> str:
        params = self._params_for(mode)
        return contract.config_fingerprint(params, self._pkg_versions)

    def _params_for(self, mode: str) -> dict:
        from .engine import default_params

        return default_params(
            mode,
            render_scale=self.settings.render_scale,
            doc_orientation=self.settings.doc_orientation_classify,
            doc_unwarping=self.settings.doc_unwarping,
            textline_orientation=self.settings.textline_orientation,
        )

    # ---- 工作循环 ----
    def _loop(self) -> None:
        while not self._stop.is_set():
            job_id = None
            with self._lock:
                if self._queue:
                    job_id = self._queue.popleft()
            if job_id is None:
                self._wake.wait(timeout=0.5)
                self._wake.clear()
                continue
            try:
                self._run_job(job_id)
            except Exception as exc:  # 引擎级/未知异常：任务失败，循环继续
                with self._lock:
                    record = self._jobs.get(job_id)
                    if record and record["state"] not in ("cancelled",):
                        record["state"] = "failed"
                        record["error"] = {"code": getattr(exc, "code", "OCR_INTERNAL_ERROR"),
                                           "message": str(exc)[:300]}
                        record["finished_at"] = _now()
                        self._persist(job_id)
                self._engine = None  # 引擎可能处于坏状态，下个任务重新 warm_up

    def _run_job(self, job_id: str) -> None:
        with self._lock:
            record = self._jobs[job_id]
            mode = record["mode"]
            record["state"] = "loading"
            record["started_at"] = _now()
            self._persist(job_id)
        if job_id in self._cancel:
            self._finish(job_id, "cancelled")
            return
        params = self._params_for(mode)
        self._ensure_engine(mode, params)
        with self._lock:
            record["state"] = "running"
            self._persist(job_id)

        pdf_path = self._job_dir(job_id) / "input.pdf"
        pdf_bytes = pdf_path.read_bytes()
        done: set[int] = set(record["done_pages"])
        failed: dict[str, str] = dict(record["failed_pages"])
        for page_no in record["pages_requested"]:
            if job_id in self._cancel:
                self._finish(job_id, "cancelled")
                return
            if page_no in done:
                continue
            cache_path = self._cache_page_path(mode, record["input"]["sha256"], page_no)
            try:
                if cache_path.exists():
                    # 缓存命中：页结果 + 裁图一并复用（artifacts 拷回任务目录，保证可下载）
                    result = json.loads(cache_path.read_text(encoding="utf-8"))
                    result["cache_hit"] = True
                    _atomic_write_json(self._job_dir(job_id) / "pages" / f"{page_no}.json", result)
                    for f in (cache_path.parent / "artifacts").glob("*.png"):
                        shutil.copy2(f, self._job_dir(job_id) / "artifacts" / f.name)
                else:
                    image = self._render_page(pdf_bytes, page_no)
                    result = self._engine.run_page(
                        image, page_no, crop_dir=self._job_dir(job_id) / "artifacts")
                    issues = contract.validate_page(result)
                    if issues:
                        result = contract.make_page_result(
                            page_no, status="failed", text="", page_meta={},
                            elapsed_ms=result.get("elapsed_ms", 0),
                            error={"code": "OCR_CONTRACT_VIOLATION", "message": "; ".join(issues[:5])})
                    self._store_cache(mode, record["input"]["sha256"], page_no, result,
                                      self._job_dir(job_id) / "artifacts")
                    _atomic_write_json(self._job_dir(job_id) / "pages" / f"{page_no}.json", result)
            except Exception as exc:
                code = getattr(exc, "code", None) or "OCR_PAGE_ERROR"
                if isinstance(exc, EngineUnavailable):
                    raise  # 引擎不可用属任务级失败，交给 _loop 处理
                result = contract.make_page_result(
                    page_no, status="failed", text="", page_meta={},
                    error={"code": str(code), "message": str(exc)[:300]})
                _atomic_write_json(self._job_dir(job_id) / "pages" / f"{page_no}.json", result)
            # 页级检查点
            with self._lock:
                if result["status"] == "ok":
                    done.add(page_no)
                    record["done_pages"] = sorted(done)
                else:
                    failed[str(page_no)] = result["error"]["code"]
                    record["failed_pages"] = failed
                record["progress"] = {"total": len(record["pages_requested"]),
                                      "done": len(done), "failed": len(failed)}
                self._persist(job_id)
        self._finish(job_id, "completed" if not failed else "partial")

    def _finish(self, job_id: str, state: str) -> None:
        with self._lock:
            record = self._jobs[job_id]
            record["state"] = state
            record["finished_at"] = _now()
            record["cancel_requested"] = False
            self._cancel.discard(job_id)
            self._persist(job_id)
        self._wake.set()

    # ---- 存取辅助 ----
    def _persist(self, job_id: str) -> None:
        _atomic_write_json(self._job_dir(job_id) / "job.json", self._jobs[job_id])

    def _job_dir(self, job_id: str) -> Path:
        return self.settings.jobs_dir / job_id

    def _cache_page_path(self, mode: str, file_sha: str, page_no: int) -> Path:
        # 目录名取 32 hex（128 位）截断：完整 sha256 与配置指纹仍逐字记录在
        # result.json / job.json 内；128 位碰撞在 10^9 条目下概率 < 10^-20，
        # 换取 Windows MAX_PATH 下的可用性。
        fp = self.config_fingerprint(mode)
        return (self.settings.cache_dir / mode / file_sha[:32] / fp[:32] / f"p{page_no}"
                / "result.json")

    def _store_cache(self, mode: str, file_sha: str, page_no: int, result: dict, artifacts_dir: Path) -> None:
        page_dir = self._cache_page_path(mode, file_sha, page_no).parent
        page_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_json(page_dir / "result.json", result)
        crop_files = list(artifacts_dir.glob(f"p{page_no}-b*.png"))
        if crop_files:
            dst = page_dir / "artifacts"
            dst.mkdir(exist_ok=True)
            for f in crop_files:
                shutil.copy2(f, dst / f.name)

    def _render_page(self, pdf_bytes: bytes, page_no: int) -> bytes:
        import io as _io

        import pypdfium2 as pdfium
        from PIL import Image

        doc = pdfium.PdfDocument(_io.BytesIO(pdf_bytes))
        try:
            page = doc[page_no - 1]
            bitmap = page.render(scale=self.settings.render_scale)
            img = bitmap.to_pil()
            buf = _io.BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue()
        finally:
            doc.close()

    @staticmethod
    def _pdf_page_count(data: bytes) -> int:
        import io as _io

        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(_io.BytesIO(data))
        try:
            return len(doc)
        finally:
            doc.close()

    def _summary(self, record: dict) -> dict:
        return {k: record[k] for k in ("job_id", "state", "mode", "created_at", "progress")}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + f".{int(time.time() * 1000) % 1000:03d}Z"
