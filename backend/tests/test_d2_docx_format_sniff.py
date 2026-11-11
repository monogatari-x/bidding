"""D2 回归：假 DOCX（老版 .doc / RTF / HTML / 改扩展名）识别与可读报错。

背景：生产反馈「DOCX 虚拟页@1.2.0 / 0 页 / File is not a zip file」，
根因是老版 .doc（OLE2 复合文档）被当作 .docx 上传。
详见 docs/2026-11-11-DOCX虚拟页解析失败-排查记录.md。
"""
import io
import zipfile
from uuid import UUID

import pytest

from app.seed import TENANT_DEMO, USER_ALICE
from app.services import parse_docx

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

OLE2_DOC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 1024
RTF_TEXT = b"{\\rtf1\\ansi\\deff0 fake rtf document}"
HTML_TEXT = b"<!DOCTYPE html><html><body>fake docx</body></html>"


def _make_docx() -> bytes:
    from docx import Document

    doc = Document()
    doc.add_paragraph("招标文件：格式嗅探回归测试")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _upload(client, pid, content, filename, mime):
    parts = [
        ("file", (filename, content, mime)),
        ("role", (None, "tender")),
        ("classification", (None, "local_only")),
        ("scope", (None, "project_common")),
    ]
    return client.post(f"/api/v1/projects/{pid}/documents", files=parts)


@pytest.fixture()
def project_id(as_alice):
    r = as_alice.post(
        "/api/v1/projects",
        json={"name": "DOCX格式嗅探测试", "engineering_type": "river", "service_stage": "初步设计"},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_sniff_format_recognizes_real_and_fake_docx():
    assert parse_docx.sniff_format(_make_docx()) == "docx"
    assert parse_docx.docx_format_problem(_make_docx()) is None
    assert parse_docx.sniff_format(OLE2_DOC) == "ole2"
    assert parse_docx.sniff_format(RTF_TEXT) == "rtf"
    assert parse_docx.sniff_format(HTML_TEXT) == "html"
    assert parse_docx.sniff_format(b"%PDF-1.7 ...") == "pdf"
    assert parse_docx.sniff_format(b"") == "empty"


def test_zip_without_docx_main_part_is_not_docx():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("xl/workbook.xml", "<workbook/>")
    content = buf.getvalue()
    assert parse_docx.sniff_format(content) == "zip"
    assert "ZIP 压缩包" in (parse_docx.docx_format_problem(content) or "")


def test_docx_content_type_fallback_for_nonstandard_main_part():
    """合规 OPC 包的主部件路径不必是 word/document.xml，按内容类型兜底识别。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<Types><Override PartName="/word/main2.xml" ContentType="application/'
            'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        )
        zf.writestr("word/main2.xml", "<document/>")
    assert parse_docx.sniff_format(buf.getvalue()) == "docx"


def test_truncated_docx_is_reported_as_damaged_zip():
    """上传截断的 DOCX：仍按 ZIP 魔数进入检查，但提示结构损坏而不是"缺少主部件"。"""
    content = _make_docx()[:100]
    assert parse_docx.sniff_format(content) == "damaged_zip"
    assert "损坏" in (parse_docx.docx_format_problem(content) or "")


@pytest.mark.parametrize(
    "content,keyword",
    [
        (OLE2_DOC, "老版 Word"),
        (RTF_TEXT, "RTF"),
        (HTML_TEXT, "HTML"),
    ],
)
def test_upload_rejects_fake_docx_with_readable_message(as_alice, project_id, content, keyword):
    r = _upload(as_alice, project_id, content, "（磋商文件）测试.docx", DOCX_MIME)
    assert r.status_code == 415, r.text
    body = r.json()
    assert body["code"] == "FILE_SIGNATURE_MISMATCH"
    assert keyword in body["message"]
    assert ".docx" in body["message"]
    assert "zip file" not in body["message"].lower()


def test_parse_existing_fake_docx_version_reports_readable_failure(as_alice, project_id):
    """模拟修复前已入库的假 DOCX：解析仍如实失败，但错误可读、不再暴露裸英文异常。"""
    from app.db import SessionLocal
    from app.models import Document, DocumentVersion
    from app.storage import save

    object_key, sha256, size = save(OLE2_DOC)
    with SessionLocal() as db:
        doc = Document(
            tenant_id=TENANT_DEMO,
            project_id=UUID(project_id),
            role="tender",
            title="假DOCX已入库",
            classification="local_only",
            created_by=USER_ALICE,
        )
        db.add(doc)
        db.flush()
        version = DocumentVersion(
            tenant_id=TENANT_DEMO,
            document_id=doc.id,
            revision=1,
            original_filename="假DOCX.docx",
            object_key=object_key,
            sha256=sha256,
            size_bytes=size,
            mime=DOCX_MIME,
            created_by=USER_ALICE,
        )
        db.add(version)
        db.commit()
        version_id = version.id

    run = as_alice.post(f"/api/v1/document-versions/{version_id}/parse").json()
    assert run["status"] == "failed"
    assert run["total_pages"] == 0
    first = run["errors"][0]
    assert first["code"] == "DOCX_FORMAT_MISMATCH"
    assert "老版 Word" in first["message"]
    assert "zip file" not in first["message"].lower()
