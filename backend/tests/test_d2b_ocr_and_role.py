"""D2 复核修正项回归测试：role 版本 bug（GPT 复核 P1）+ OCR 端点边界（P0-1 业务接入）。

真 OCR（subprocess PaddleOCR）不进单测（模型加载 ~30s），以 S1 真实文件闭环验证；
单测覆盖：未解析 409、无待核对页空返回、role/classification 在新版本上传时不变。
"""
import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def _make_pdf(pages: list[str | None]) -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for t in pages:
        if t:
            c.setFont("Helvetica", 12)
            c.drawString(72, 720, t)
        c.showPage()
    c.save()
    return buf.getvalue()


PDF_A = _make_pdf(["tender main content page one with enough text."])
PDF_A2 = _make_pdf(["tender revised page one content for the second revision."])


@pytest.fixture()
def project(as_alice):
    r = as_alice.post(
        "/api/v1/projects",
        json={"name": "D2b复核修正项目", "engineering_type": "river", "service_stage": "初步设计"},
    )
    return r.json()["id"]


def _upload(client, pid, content, filename="a.pdf", **overrides):
    parts = [("file", (filename, content, "application/pdf"))]
    data = {"role": "tender", "classification": "local_only", "scope": "project_common"}
    data.update(overrides)
    for k, v in data.items():
        parts.append((k, (None, str(v))))
    return client.post(f"/api/v1/projects/{pid}/documents", files=parts)


def test_role_not_changed_by_new_version(as_alice, project):
    """GPT 复核 P1：补遗作为同文档新版本上传时，role 不得被表单值污染。"""
    r1 = _upload(as_alice, project, PDF_A, title="招标文件")
    doc_id = r1.json()["id"]
    v1 = r1.json()["latest_version"]["id"]
    # 用 role=addendum 给同一文档传第二版（内容修订场景）
    r2 = _upload(as_alice, project, PDF_A2, document_id=doc_id, role="addendum")
    assert r2.status_code == 201, r2.text
    body = r2.json()
    assert body["role"] == "tender", "同文档新版本不得改变文档 role"
    assert body["latest_version"]["revision"] == 2
    assert body["latest_version"]["predecessor_id"] == v1
    # 列表口径一致
    docs = as_alice.get(f"/api/v1/projects/{project}/documents").json()
    assert docs[0]["role"] == "tender"


def test_ocr_requires_parse_first(as_alice, project):
    r = _upload(as_alice, project, PDF_A)
    vid = r.json()["latest_version"]["id"]
    resp = as_alice.post(f"/api/v1/document-versions/{vid}/ocr")
    assert resp.status_code == 409
    assert resp.json()["code"] == "NOT_PARSED"


def test_ocr_no_review_pages_returns_empty(as_alice, project):
    r = _upload(as_alice, project, PDF_A)
    vid = r.json()["latest_version"]["id"]
    as_alice.post(f"/api/v1/document-versions/{vid}/parse")
    resp = as_alice.post(f"/api/v1/document-versions/{vid}/ocr")
    assert resp.status_code == 200
    assert resp.json()["ocr_pages"] == []
    assert resp.json()["parse_run"]["parser_id"] == "pypdf-textlayer"


def test_ocr_unauthorized_user(as_alice, as_bob, project):
    r = _upload(as_alice, project, PDF_A)
    vid = r.json()["latest_version"]["id"]
    resp = as_bob.post(f"/api/v1/document-versions/{vid}/ocr")
    assert resp.status_code == 403


def test_docx_ocr_rejected(as_alice, project):
    # 用真实 DOCX（2026-11-11 起上传入口按魔数验真，裸 ZIP 会被 415 拒绝）
    from docx import Document

    buf = io.BytesIO()
    doc = Document()
    doc.add_paragraph("DOCX 资料：OCR 仅支持 PDF。")
    doc.save(buf)
    files = {"file": ("d.docx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}
    form = {"role": "reference", "classification": "local_only", "scope": "project_common"}
    r = as_alice.post(f"/api/v1/projects/{project}/documents", files=files, data=form)
    vid = r.json()["latest_version"]["id"]
    resp = as_alice.post(f"/api/v1/document-versions/{vid}/ocr")
    assert resp.status_code == 422
    assert resp.json()["code"] == "UNSUPPORTED_TYPE_PENDING"
