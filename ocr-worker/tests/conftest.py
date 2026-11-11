"""测试公共设施：临时 Settings、FakeEngine、等待工具。"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # noqa: 让 ocr-worker.app 可导入

import pytest

from app.config import Settings


def make_settings(tmp_path: Path, **overrides) -> Settings:
    for key, val in {
        "OCR_WORKER_DATA": str(tmp_path / "data"),
        "OCR_WORKER_DEVICE": "gpu:0",
        "OCR_WORKER_QUEUE_DEPTH": "4",
    }.items():
        os.environ[key] = val
    settings = Settings()
    for k, v in overrides.items():
        setattr(settings, k, v)
    return settings


class FakeEngine:
    """确定性假引擎：记录调用，支持按页失败/坏结果注入。"""

    def __init__(self, mode: str = "structured", fail_pages=(), bad_pages=()):
        self.mode = mode
        self.loaded = False
        self.calls: list[int] = []
        self.fail_pages = set(fail_pages)
        self.bad_pages = set(bad_pages)

    def warm_up(self):
        self.loaded = True

    def run_page(self, image_bytes, page_no, crop_dir=None):
        self.calls.append(page_no)
        from app import contract

        if page_no in self.fail_pages:
            raise RuntimeError(f"page {page_no} blew up")
        blocks = [
            contract.make_block(page_no, 0, "text", [10, 10, 200, 30], f"第{page_no}页正文内容。"),
            contract.make_block(page_no, 1, "table", [10, 40, 200, 120], "", table_ref="table_1"),
        ]
        result = contract.make_page_result(
            page_no, status="ok",
            text=f"第{page_no}页正文内容。\n标准名称 得分",
            page_meta={"width_px": 2480, "height_px": 3508, "render_scale": 2.0},
            blocks=blocks, markdown=f"# 第{page_no}页",
            html_tables={"table_1": "<table><tr><td>标准名称</td><td>得分</td></tr></table>"},
            formulas=["$Q=AR^{2/3}$"] if page_no % 2 == 0 else [],
            review_flags=[], elapsed_ms=5,
        )
        if page_no in self.bad_pages:
            del result["text"]  # 制造契约违规
        if crop_dir is not None and page_no % 2 == 0:
            (Path(crop_dir) / f"p{page_no}-b03.png").write_bytes(b"\x89PNG-fake-crop")
        return result


def wait_state(manager, job_id, states, timeout=10.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = manager.get(job_id)
        if record and record["state"] in states:
            return record["state"]
        time.sleep(0.05)
    final = manager.get(job_id)
    raise AssertionError(f"job {job_id} did not reach {states} in {timeout}s (final={final and final['state']}, progress={final and final['progress']}, failed_pages={final and final['failed_pages']}, error={final and final['error']})")


@pytest.fixture()
def pdf_bytes():
    return b"%PDF-1.4\nfake-bytes-for-unit-test"


@pytest.fixture()
def png_bytes():
    try:
        import io

        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (64, 64), "white").save(buf, format="PNG")
        return buf.getvalue()
    except ImportError:
        return b"\x89PNG-not-real"
