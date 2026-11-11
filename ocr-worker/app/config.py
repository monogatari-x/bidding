"""环境变量配置。全部有默认值，容器内通过 -e 覆盖。"""
from __future__ import annotations

import os
from pathlib import Path


class Settings:
    def __init__(self) -> None:
        self.host = os.environ.get("OCR_WORKER_HOST", "0.0.0.0")
        self.port = int(os.environ.get("OCR_WORKER_PORT", "8100"))
        # 数据根：任务暂存与结果缓存都在其下；容器内建议挂named volume
        self.data_root = Path(os.environ.get("OCR_WORKER_DATA", "/data"))
        self.jobs_dir = self.data_root / "jobs"
        self.cache_dir = self.data_root / "cache"
        # 限制
        self.max_upload_mb = int(os.environ.get("OCR_WORKER_MAX_UPLOAD_MB", "200"))
        self.max_pages_per_job = int(os.environ.get("OCR_WORKER_MAX_PAGES", "600"))
        self.queue_depth = int(os.environ.get("OCR_WORKER_QUEUE_DEPTH", "8"))
        # 引擎
        self.device = os.environ.get("OCR_WORKER_DEVICE", "gpu:0")
        self.allow_cpu_fallback = os.environ.get("OCR_WORKER_ALLOW_CPU_FALLBACK", "0") == "1"
        self.render_scale = float(os.environ.get("OCR_WORKER_RENDER_SCALE", "2.0"))
        self.doc_orientation_classify = os.environ.get("OCR_WORKER_DOC_ORIENTATION", "0") == "1"
        self.doc_unwarping = os.environ.get("OCR_WORKER_DOC_UNWARPING", "0") == "1"
        self.textline_orientation = os.environ.get("OCR_WORKER_TEXTLINE_ORIENTATION", "0") == "1"
        # 内部访问令牌；未设置时不鉴权（仅限内网/回环部署）
        self.api_token = os.environ.get("OCR_WORKER_TOKEN", "")


settings = Settings()
