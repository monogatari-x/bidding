"""ocr-worker HTTP 客户端（D 包：技术标接入常驻 GPU 解析服务）。

对接 ocr-worker（仓库 ../ocr-worker，生产 127.0.0.1:8100）：
提交 PDF → 轮询异步作业 → 拉取逐页结构化结果。

设计约束：
- stdlib urllib（与 workbench_auth 同风格），不给生产镜像引入新依赖；
- 任何失败抛 OcrWorkerError(code)，由 processing.run_ocr_worker 映射为任务级
  RuntimeError 码；绝不静默回退（GPT 复核要求：GPU 不可用不得伪装成功）；
- 不持有业务库；服务地址/令牌只来自服务端配置。
"""
from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request as URLRequest, urlopen

from app.config import settings


class OcrWorkerError(RuntimeError):
    """code 进入 ProcessingTask.error 与 ParseRun.errors，用稳定大写码。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _request(method: str, path: str, *, data: bytes | None = None,
             headers: dict | None = None, timeout: float = 60.0):
    url = settings.ocr_worker_url.rstrip('/') + path
    head = {'Accept': 'application/json', **(headers or {})}
    if settings.ocr_worker_token:
        head['Authorization'] = f'Bearer {settings.ocr_worker_token}'
    req = URLRequest(url, data=data, headers=head, method=method)
    try:
        with urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, body
    except HTTPError as exc:
        detail = exc.read()[:300].decode('utf-8', 'replace')
        code = {429: 'OCR_WORKER_BUSY'}.get(exc.code, 'OCR_WORKER_ERROR')
        raise OcrWorkerError(code, f'worker {path} HTTP {exc.code}: {detail}') from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise OcrWorkerError('OCR_WORKER_UNAVAILABLE', f'worker 不可达 {path}: {exc}') from exc


def submit(pdf_bytes: bytes, pages: list[int], mode: str | None = None) -> str:
    """上传 PDF 并指定页号集合；返回 job_id。multipart 手工拼装（stdlib 无内置）。"""
    mode = mode or settings.ocr_worker_mode
    boundary = '----bidpoc-ocr-worker-boundary'
    parts = []
    for name, value in (('mode', mode), ('pages', ','.join(map(str, sorted(set(pages)))))):
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        )
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="doc.pdf"\r\n'
        f'Content-Type: application/pdf\r\n\r\n'.encode() + pdf_bytes + b'\r\n'
    )
    parts.append(f'--{boundary}--\r\n'.encode())
    body = b''.join(parts)
    status, raw = _request('POST', '/v1/jobs', data=body, timeout=120.0,
                           headers={'Content-Type': f'multipart/form-data; boundary={boundary}'})
    payload = json.loads(raw)
    return str(payload['job_id'])


def get_job(job_id: str) -> dict:
    _, raw = _request('GET', f'/v1/jobs/{job_id}', timeout=15.0)
    return json.loads(raw)


def result_pages(job_id: str) -> dict[str, dict]:
    """返回 {'<page_no>': page_result}，含运行中的部分结果（逐页检查点）。"""
    _, raw = _request('GET', f'/v1/jobs/{job_id}/result', timeout=30.0)
    return json.loads(raw).get('pages') or {}


def cancel(job_id: str) -> None:
    try:
        _request('DELETE', f'/v1/jobs/{job_id}', timeout=15.0)
    except OcrWorkerError:
        pass  # 取消失败不掩盖主错误；worker 侧有界队列可自恢复
