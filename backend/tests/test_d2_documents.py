"""D2 验收测试：上传、签名校验、scope 约定（F1）、版本链、hash 去重不共享权限、PDF 页覆盖台账、幂等解析。

合成 PDF 用 reportlab 生成：3 页正常文字 + 1 页完全空白 + 1 页文字过短（疑似扫描）。
"""
import io

import pypdf
import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas


def _make_pdf(pages: list[str | None]) -> bytes:
    """pages: 每页要写的文字；None 表示空白页。"""
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for text in pages:
        if text:
            c.setFont("Helvetica", 12)
            c.drawString(72, 720, text)
        c.showPage()
    c.save()
    return buf.getvalue()


@pytest.fixture()
def project_and_lot(as_alice):
    r = as_alice.post(
        "/api/v1/projects",
        json={"name": "D2文档测试项目", "engineering_type": "river", "service_stage": "初步设计"},
    )
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    lot = as_alice.post(f"/api/v1/projects/{pid}/lots", json={"code": "LOT-D2", "name": "测试标段"}).json()
    return pid, lot["id"]


def _upload(client, pid, content: bytes, filename="tender.pdf", **overrides):
    """multipart 上传。注：本机 httpx/starlette 组合下 data 传列表不生效，
    故所有字段（含重复 lot_ids）统一走 files 列表。"""
    data = {
        "role": "tender",
        "classification": "local_only",
        "scope": "project_common",
    }
    data.update(overrides)
    parts = [("file", (filename, content, "application/pdf"))]
    for k, v in data.items():
        if k == "lot_ids":
            for item in v:
                parts.append(("lot_ids", (None, str(item))))
        else:
            parts.append((k, (None, str(v))))
    return client.post(f"/api/v1/projects/{pid}/documents", files=parts)


PDF = _make_pdf([
    "Tender document page one with enough text content here.",
    "Second page with evaluation criteria and scoring table.",
    "Third page describing service scope and deliverables list.",
    None,  # 空白页
    "ab",  # 文字过短：疑似扫描页
])


def test_upload_and_coverage_ledger(as_alice, project_and_lot):
    pid, lot_id = project_and_lot
    r = _upload(as_alice, pid, PDF)
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["role"] == "tender"
    assert doc["scope"] == "project_common"
    version_id = doc["latest_version"]["id"]

    # 解析
    r2 = as_alice.post(f"/api/v1/document-versions/{version_id}/parse")
    assert r2.status_code == 200, r2.text
    run = r2.json()
    # 台账恒等式：total = parsed + failed + blank
    assert run["total_pages"] == 5
    assert run["parsed_pages"] == 3
    assert run["blank_pages"] == 2
    assert run["failed_pages"] == 0
    assert run["total_pages"] == run["parsed_pages"] + run["failed_pages"] + run["blank_pages"]
    # 疑似扫描页进入待核对清单
    assert run["review_page_nos"] == [4, 5]
    assert run["status"] == "needs_review"

    # 幂等：重复解析返回同一 ParseRun
    r3 = as_alice.post(f"/api/v1/document-versions/{version_id}/parse")
    assert r3.json()["id"] == run["id"]


def test_scope_rules(project_and_lot, as_alice):
    pid, lot_id = project_and_lot
    # project_common 带 lot_ids → 422
    r = _upload(as_alice, pid, PDF, scope="project_common", lot_ids=[lot_id])
    assert r.status_code == 422 and r.json()["code"] == "SCOPE_LOT_CONFLICT"
    # selected_lots 不带 → 422
    r = _upload(as_alice, pid, PDF, scope="selected_lots")
    assert r.status_code == 422 and r.json()["code"] == "SCOPE_LOT_REQUIRED"
    # 选中模式合法
    r = _upload(as_alice, pid, PDF, scope="selected_lots", lot_ids=[lot_id])
    assert r.status_code == 201
    assert r.json()["scope"] == "selected_lots"
    assert r.json()["lot_ids"] == [lot_id]


def test_signature_mismatch_rejected(project_and_lot, as_alice):
    pid, _ = project_and_lot
    fake = b"this is not a pdf at all" * 10
    r = _upload(as_alice, pid, fake, filename="fake.pdf")
    assert r.status_code == 415
    assert r.json()["code"] == "FILE_SIGNATURE_MISMATCH"


def test_version_chain_and_hash_dedupe(project_and_lot, as_alice):
    pid, lot_id = project_and_lot
    r1 = _upload(as_alice, pid, PDF, title="招标文件")
    doc1 = r1.json()
    v1 = doc1["latest_version"]
    # 同一 document 传第二版（内容不同）
    pdf2 = _make_pdf(["revised page one content for version two."])
    r2 = _upload(as_alice, pid, pdf2, document_id=doc1["id"], role="addendum", classification="local_only", scope="project_common")
    assert r2.status_code == 201
    v2 = r2.json()["latest_version"]
    assert v2["revision"] == 2
    assert v2["predecessor_id"] == v1["id"]
    assert v2["sha256"] != v1["sha256"]
    # D4：文档列表返回完整版本链（新→旧）
    listed = next(d for d in as_alice.get(f"/api/v1/projects/{pid}/documents").json() if d["id"] == doc1["id"])
    assert [v["revision"] for v in listed["versions"]] == [2, 1]
    # 同内容跨项目去重：object_key 相同（磁盘一份），但业务行独立
    other = as_alice.post("/api/v1/projects", json={"name": "D2去重对照项目", "engineering_type": "reservoir", "service_stage": "初步设计"}).json()
    r3 = _upload(as_alice, other["id"], PDF)
    v3 = r3.json()["latest_version"]
    assert v3["sha256"] == v1["sha256"]  # 内容相同
    assert v3["id"] != v1["id"]  # 记录独立 → 权限不共享


def test_outsider_cannot_upload_or_list(project_and_lot, as_alice, as_bob):
    pid, _ = project_and_lot
    _upload(as_alice, pid, PDF)
    # bob 上传被拒
    r = _upload(as_bob, pid, PDF)
    assert r.status_code == 403
    # bob 列表被拒
    r2 = as_bob.get(f"/api/v1/projects/{pid}/documents")
    assert r2.status_code == 403


def test_cross_project_lot_rejected(project_and_lot, as_alice):
    pid, _ = project_and_lot
    other = as_alice.post("/api/v1/projects", json={"name": "D2跨项目标段", "engineering_type": "river", "service_stage": "初步设计"}).json()
    other_lot = as_alice.post(f"/api/v1/projects/{other['id']}/lots", json={"code": "LOT-X", "name": "外项目标段"}).json()
    r = _upload(as_alice, pid, PDF, scope="selected_lots", lot_ids=[other_lot["id"]])
    assert r.status_code == 422
    assert r.json()["code"] == "LOT_PROJECT_MISMATCH"


def _make_docx() -> bytes:
    """生成含正文+表格的合法 DOCX（D4：DOCX 走虚拟页解析）。"""
    from docx import Document

    doc = Document()
    doc.add_paragraph("招标文件：测试项目")
    doc.add_paragraph("投标人须知前附表")
    doc.add_paragraph("项目编号：TEST-2026-001")
    doc.add_paragraph("投标截止时间：2026年5月20日9时30分")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "条款"
    table.cell(0, 1).text = "内容"
    table.cell(1, 0).text = "服务期限"
    table.cell(1, 1).text = "90日历天"
    doc.add_paragraph("评标办法：综合评估法")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def test_docx_upload_and_parse(project_and_lot, as_alice):
    """D4：DOCX 通过虚拟页解析，页块数=虚拟页数，文本含关键章节。"""
    pid, _ = project_and_lot
    parts = [
        ("file", ("tender.docx", _make_docx(), DOCX_MIME)),
        ("role", (None, "tender")),
        ("classification", (None, "local_only")),
        ("scope", (None, "project_common")),
    ]
    r = as_alice.post(f"/api/v1/projects/{pid}/documents", files=parts)
    assert r.status_code == 201, r.text
    vid = r.json()["latest_version"]["id"]
    run = as_alice.post(f"/api/v1/document-versions/{vid}/parse").json()
    assert run["status"] in ("succeeded", "needs_review"), run
    assert run["parser_id"] == "python-docx-virtualpage"
    assert run["total_pages"] > 0
    assert run["total_pages"] == run["parsed_pages"] + run["failed_pages"] + run["blank_pages"]

    blocks = as_alice.get(
        f"/api/v1/projects/{pid}/source-blocks?version_id={vid}&block_type=page"
    ).json()
    assert len(blocks) == run["total_pages"]
    assert all(b["extraction_quality"] == "docx" for b in blocks)
    full = "\n".join(b["text"] for b in blocks)
    assert "投标人须知" in full and "评标办法" in full
    assert "90 | 日历天" in full or "90日历天" in full  # 表格按行拼接

    # 补块端点同样支持 DOCX
    rebuilt = as_alice.post(f"/api/v1/document-versions/{vid}/blocks").json()
    assert rebuilt["blocks"] == run["total_pages"]


def test_legacy_doc_still_unsupported(project_and_lot, as_alice):
    """旧版 .doc 仍明确报 UNSUPPORTED_TYPE_PENDING，不假成功。"""
    pid, _ = project_and_lot
    parts = [
        ("file", ("legacy.doc", b"\xd0\xcf\x11\xe0legacy", "application/msword")),
        ("role", (None, "reference")),
        ("classification", (None, "local_only")),
        ("scope", (None, "project_common")),
    ]
    r = as_alice.post(f"/api/v1/projects/{pid}/documents", files=parts)
    assert r.status_code == 201, r.text
    vid = r.json()["latest_version"]["id"]
    run = as_alice.post(f"/api/v1/document-versions/{vid}/parse").json()
    assert run["status"] == "failed"
    assert run["errors"][0]["code"] == "UNSUPPORTED_TYPE_PENDING"
