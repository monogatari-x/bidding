"""FastAPI 路由层（薄壳）：鉴权、参数校验、 JobManager 适配。

仅内网部署；可选 Bearer 令牌（OCR_WORKER_TOKEN）。
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from .config import settings
from .engine import EngineError
from .jobs import JobManager, JobRejected, QueueFull

app = FastAPI(title="ocr-worker", version="1.0.0")
manager = JobManager(settings)


@app.on_event("startup")
def _startup() -> None:
    manager.start()


# ---- 鉴权 ----
@app.middleware("http")
async def _auth(request: Request, call_next):
    if settings.api_token and request.url.path not in ("/healthz",):
        header = request.headers.get("authorization", "")
        if header != f"Bearer {settings.api_token}":
            return JSONResponse({"error": {"code": "OCR_UNAUTHORIZED"}}, status_code=401)
    return await call_next(request)


# ---- 探活 ----
@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/readyz")
def readyz():
    engine = manager._engine
    return {"ready": bool(engine and engine.loaded), "mode": manager._engine_mode,
            "device": settings.device}


# ---- 任务 ----
@app.post("/v1/jobs", status_code=202)
async def create_job(file: UploadFile = File(...), mode: str = Form("structured"),
                     pages: str = Form("")):
    data = await file.read()
    page_list = _parse_pages(pages)
    try:
        job_id = manager.submit(data, mode, page_list)
    except QueueFull:
        raise HTTPException(429, "队列已满，稍后重试")
    except JobRejected as exc:
        raise HTTPException(400, f"{exc.code}: {exc}")
    return {"job_id": job_id, "state": "queued"}


@app.get("/v1/jobs")
def list_jobs():
    return {"jobs": manager.list_jobs()}


@app.get("/v1/jobs/{job_id}")
def get_job(job_id: str):
    record = manager.get(job_id)
    if record is None:
        raise HTTPException(404, "job not found")
    return record


@app.get("/v1/jobs/{job_id}/result")
def get_result(job_id: str):
    record = manager.get(job_id)
    if record is None:
        raise HTTPException(404, "job not found")
    return manager.result_pages(job_id)


@app.delete("/v1/jobs/{job_id}")
def cancel_job(job_id: str):
    if not manager.cancel(job_id):
        raise HTTPException(404, "job not found or not cancellable")
    return {"job_id": job_id, "cancelled": True}


@app.get("/v1/jobs/{job_id}/artifacts/{name}")
def get_artifact(job_id: str, name: str):
    # 只允许纯文件名，杜绝路径穿越
    if "/" in name or "\\" in name or name.startswith("."):
        raise HTTPException(400, "bad artifact name")
    path = Path(settings.jobs_dir) / job_id / "artifacts" / name
    if not path.is_file():
        raise HTTPException(404, "artifact not found")
    return FileResponse(path)


def _parse_pages(raw: str) -> list[int] | None:
    raw = (raw or "").strip()
    if not raw or raw.lower() == "all":
        return None
    out: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, _, hi = part.partition("-")
            out.extend(range(int(lo), int(hi) + 1))
        else:
            out.append(int(part))
    return sorted(set(out))
