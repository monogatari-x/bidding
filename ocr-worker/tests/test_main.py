"""路由层冒烟测试（TestClient + FakeEngine，不依赖 paddle）。"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# 必须在导入 app.main 前设置数据目录（Windows 下 /data 不可写）
_TMP = tempfile.mkdtemp(prefix="ocrw-api-")
os.environ.setdefault("OCR_WORKER_DATA", _TMP)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import manager  # noqa: E402
from app.main import app  # noqa: E402
from tests.conftest import FakeEngine  # noqa: E402


def _patch_engine():
    engine = FakeEngine()
    manager._engine_factory = lambda mode, device, params: engine
    manager._render_page = lambda pdf, p: b"img"
    manager._pdf_page_count = staticmethod(lambda data: 2)
    return engine


def test_health_and_ready():
    with TestClient(app) as client:
        assert client.get("/healthz").json() == {"ok": True}
        body = client.get("/readyz").json()
        assert "ready" in body


def test_job_lifecycle():
    _patch_engine()
    with TestClient(app) as client:
        resp = client.post("/v1/jobs", files={"file": ("t.pdf", b"%PDF-1.4 x", "application/pdf")},
                           data={"mode": "structured", "pages": "1"})
        assert resp.status_code == 202, resp.text
        job_id = resp.json()["job_id"]

        record = client.get(f"/v1/jobs/{job_id}").json()
        assert record["input"]["pages_total"] == 2

        import time

        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if client.get(f"/v1/jobs/{job_id}").json()["state"] in ("completed", "partial", "failed"):
                break
            time.sleep(0.05)
        record = client.get(f"/v1/jobs/{job_id}").json()
        assert record["state"] == "completed"

        result = client.get(f"/v1/jobs/{job_id}/result").json()
        assert "1" in result["pages"]

        listing = client.get("/v1/jobs").json()["jobs"]
        assert any(j["job_id"] == job_id for j in listing)

        assert client.delete(f"/v1/jobs/{job_id}").status_code == 404  # 已完结不可取消


def test_bad_upload_rejected():
    _patch_engine()
    with TestClient(app) as client:
        resp = client.post("/v1/jobs", files={"file": ("t.txt", b"not a pdf", "text/plain")},
                           data={"mode": "structured"})
        assert resp.status_code == 400


def test_pages_range_parsing():
    from app.main import _parse_pages

    assert _parse_pages("") is None
    assert _parse_pages("all") is None
    assert _parse_pages("1,2,3") == [1, 2, 3]
    assert _parse_pages("2-4,1") == [1, 2, 3, 4]
