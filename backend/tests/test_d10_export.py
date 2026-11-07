"""D10 验收测试：Word 模板样式 + DOCX 导出结构 + 权限/审计/重复导出。

不访问真实 LLM；SQLite 与 PostgreSQL(bid_poc_test) 双库可跑。
"""
import hashlib
from uuid import UUID

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt

from app.db import SessionLocal
from app.models import (
    AuditEvent,
    Chapter,
    ChapterRevision,
    ExportJob,
)
from app.seed import TENANT_DEMO, USER_CAROL
from app.services.docx_template import DEFAULT_TEMPLATE_PATH, build_template

from tests.test_d8_chapters import _add_member, _block
from tests.test_d9_outline_and_regen import _revision

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


@pytest.fixture()
def project(as_alice):
    r = as_alice.post(
        "/api/v1/projects",
        json={"name": "D10导出测试项目", "engineering_type": "river", "service_stage": "初步设计"},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _chapters(pid, n=13, *, titles=None):
    db = SessionLocal()
    try:
        rows = []
        for i in range(n):
            title = titles[i] if titles else f"标准章节{i + 1}"
            row = Chapter(
                tenant_id=TENANT_DEMO,
                project_id=UUID(pid),
                parent_id=None,
                title=title,
                level=1,
                order_no=i + 1,
                objective=f"{title}的目标说明。",
                requirement_revision_ids=[],
                target_length=1800,
                status="draft",
                archived=False,
            )
            db.add(row)
            rows.append(row)
        db.commit()
        return [str(row.id) for row in rows]
    finally:
        db.close()


def _blocks(source_id):
    return [
        {"id": "b1", "type": "heading", "level": 2, "text": "项目概况"},
        {
            "id": "b2",
            "type": "paragraph",
            "text": "本工程综合治理河长 21.50km，治理范围以批复文件为准。",
        },
        {
            "id": "b3",
            "type": "list",
            "ordered": True,
            "items": ["复核基础资料", "开展方案比选"],
        },
        {
            "id": "b4",
            "type": "table",
            "caption": "表1 主要工作量",
            "headers": ["序号", "项目"],
            "rows": [["1", "测量"]],
        },
        {"id": "b5", "type": "image", "caption": "工程位置图"},
    ]


def _claims(source_id):
    return [
        {
            "id": "c1",
            "block_id": "b2",
            "quote": "本工程综合治理河长 21.50km，治理范围以批复文件为准。",
            "claim_type": "project_fact",
            "source_ids": [source_id],
            "fact_refs": [],
        }
    ]


def _open_questions():
    return [
        {"question": "需确认河道治理范围与批复文号。", "category": "missing_fact", "severity": "major"}
    ]


def _export(client, pid, mode="review_draft"):
    return client.post(f"/api/v1/projects/{pid}/exports", json={"mode": mode})


def _job_row(export_id):
    db = SessionLocal()
    try:
        return db.query(ExportJob).filter(ExportJob.id == UUID(str(export_id))).first()
    finally:
        db.close()


def _audits(action):
    db = SessionLocal()
    try:
        return (
            db.query(AuditEvent)
            .filter(AuditEvent.action == action)
            .order_by(AuditEvent.created_at)
            .all()
        )
    finally:
        db.close()


def _texts(doc):
    return "\n".join(p.text for p in doc.paragraphs)


# ---------------------------------------------------------------------------
# 1. 模板样式 / 域 / 占位符
# ---------------------------------------------------------------------------


def test_template_page_styles_and_fields(tmp_path):
    assert DEFAULT_TEMPLATE_PATH.is_file(), "模板文件应由 scripts/build_template.py 生成"
    doc = Document(str(DEFAULT_TEMPLATE_PATH))
    section = doc.sections[0]

    assert abs(section.page_width.cm - Cm(21).cm) < 0.01
    assert abs(section.page_height.cm - Cm(29.7).cm) < 0.01
    assert abs(section.left_margin.cm - 3.17) < 0.01
    assert abs(section.right_margin.cm - 3.17) < 0.01
    assert abs(section.top_margin.cm - 2.54) < 0.01
    assert abs(section.bottom_margin.cm - 2.54) < 0.01
    assert abs(section.header_distance.cm - 1.5) < 0.01
    assert abs(section.footer_distance.cm - 1.8) < 0.01

    body = doc.styles["Body"]
    assert body.font.size == Pt(14)
    assert body.paragraph_format.line_spacing == 1.5
    assert body.paragraph_format.first_line_indent == Pt(28)
    assert body.paragraph_format.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY

    h1 = doc.styles["Heading 1"]
    assert h1.font.size == Pt(16) and h1.font.bold
    assert h1.paragraph_format.alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert h1.paragraph_format.space_before == Pt(17)
    assert h1.paragraph_format.space_after == Pt(16.5)

    h2 = doc.styles["Heading 2"]
    assert h2.font.size == Pt(14) and h2.font.bold
    assert h2.paragraph_format.alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert h2.paragraph_format.space_before == Pt(13)
    assert h2.paragraph_format.space_after == Pt(13)

    h3 = doc.styles["Heading 3"]
    assert h3.font.size == Pt(14) and h3.font.bold
    assert h3.paragraph_format.alignment == WD_ALIGN_PARAGRAPH.LEFT
    assert h3.paragraph_format.space_before == Pt(2.5)
    assert h3.paragraph_format.space_after == Pt(2.5)

    table_text = doc.styles["Table Text"]
    assert table_text.font.size == Pt(10.5)
    caption = doc.styles["Figure Caption"]
    assert caption.font.size == Pt(10.5)
    assert caption.paragraph_format.alignment == WD_ALIGN_PARAGRAPH.CENTER

    assert "PAGE" in section.footer._element.xml
    assert "TOC" in doc.element.body.xml
    assert "updateFields" in doc.settings.element.xml
    assert "{{项目名称}}" in _texts(doc)
    assert "{{标段名称}}" in _texts(doc)
    assert "{{投标单位}}" in _texts(doc)
    assert "{{日期}}" in _texts(doc)

    # 模板只提炼版式，不复制真实方案内容
    for marker in ("S1", "凯运", "综合治理", "招标文件"):
        assert marker not in _texts(doc)

    # 生成脚本可重复执行（幂等覆盖）
    target = tmp_path / "template-again.docx"
    assert build_template(target) == target
    assert target.is_file() and target.stat().st_size > 10000


# ---------------------------------------------------------------------------
# 2. review_draft 结构
# ---------------------------------------------------------------------------


def test_export_review_draft_docx_structure(as_alice, project):
    chapter_ids = _chapters(project, 13)
    source_id = _block(project, "招标文件原文：本工程综合治理河长为21.50km。", page=7)
    _revision(
        project,
        chapter_ids[0],
        _blocks(source_id),
        claims=_claims(source_id),
        questions=_open_questions(),
    )

    r = _export(as_alice, project)
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["mode"] == "review_draft"
    assert job["status"] == "succeeded"
    assert job["file_name"].endswith(".docx")
    assert job["download_url"] == f"/api/v1/exports/{job['id']}/download"

    manifest = job["coverage_manifest"]
    assert manifest["non_official"] is True
    assert manifest["chapter_total"] == 13
    assert manifest["generated_count"] == 1
    assert manifest["missing_count"] == 12
    assert manifest["citation_count"] == 1
    assert manifest["word_count"] > 0

    row = _job_row(job["id"])
    assert row is not None
    path = row.file_path
    data = open(path, "rb").read()
    assert hashlib.sha256(data).hexdigest() == job["sha256"]
    assert job["size_bytes"] == len(data)

    doc = Document(path)
    heading1 = [p.text for p in doc.paragraphs if p.style.name == "Heading 1"]
    assert len(heading1) == 13, heading1
    assert heading1[0].startswith("第1章 标准章节1")
    assert heading1[-1].startswith("第13章 标准章节13")

    text = _texts(doc)
    assert "POC 技术标样稿" in text
    assert "非正式投标文件" in text
    assert text.count("本章待编写") == 12
    assert "本次覆盖范围说明" in text
    assert "技术标评分项覆盖" in text
    assert "商务/资信" in text and "报价" in text and "评标规则" in text
    assert "附录：引用来源（审阅草稿）" in text
    assert "测试招标文件7.pdf" in text
    assert "第 7 页" in text
    assert "治理范围以批复文件为准" in text
    assert "待确认事项" in text
    assert "需确认河道治理范围与批复文号" in text
    assert "图片待插入：工程位置图" in text
    assert "表1 主要工作量" in text
    assert "TOC" in doc.element.body.xml

    # 第一章正文段落 > 0，且标题 2 / 表格 / 引用角标存在
    # The TOC now contains real chapter names too. Delimit the body using actual
    # Heading 1 paragraphs, so a matching TOC label cannot truncate the check.
    starts = [i for i,p in enumerate(doc.paragraphs) if p.style.name == 'Heading 1']
    first_chapter = '\n'.join(p.text for p in doc.paragraphs[starts[0]:starts[1]])
    assert "项目概况" in first_chapter
    assert "本工程综合治理河长 21.50km" in first_chapter
    assert len(doc.tables) >= 1
    assert doc.tables[0].rows[0].cells[0].text == "序号"
    assert doc.tables[0].rows[0]._tr.xpath('./w:trPr/w:tblHeader')
    assert doc.tables[0].rows[1]._tr.xpath('./w:trPr/w:cantSplit')
    caption = next(p for p in doc.paragraphs if p.text == "表1 主要工作量")
    assert caption.paragraph_format.keep_with_next is True
    assert doc.tables[0].rows[0].cells[0].paragraphs[0].paragraph_format.keep_with_next is True
    superscripts = [
        run.text
        for p in doc.paragraphs
        for run in p.runs
        if run.font.superscript and "[1]" in run.text.replace('\u2060','')
    ]
    assert superscripts, "正文应带 [n] 角标"

    # 下载：鉴权、媒体类型、字节一致
    dl = as_alice.get(job["download_url"])
    assert dl.status_code == 200
    assert dl.headers["content-type"].startswith(DOCX_MIME)
    assert hashlib.sha256(dl.content).hexdigest() == job["sha256"]

    # 历史列表
    listing = as_alice.get(f"/api/v1/projects/{project}/exports")
    assert listing.status_code == 200
    payload = listing.json()
    assert payload["total"] == 1
    assert payload["items"][0]["id"] == job["id"]


def test_export_without_revision_writes_placeholder(as_alice, project):
    _chapters(project, 3)
    r = _export(as_alice, project)
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["coverage_manifest"]["generated_count"] == 0
    assert job["coverage_manifest"]["missing_count"] == 3

    doc = Document(_job_row(job["id"]).file_path)
    heading1 = [p.text for p in doc.paragraphs if p.style.name == "Heading 1"]
    assert len(heading1) == 3
    text = _texts(doc)
    assert text.count("本章待编写") == 3
    assert "本次导出未包含引用来源" in text
    assert "待确认事项" not in text


def test_empty_revision_is_treated_as_pending(as_alice, project):
    chapter_ids = _chapters(project, 2)
    _revision(project, chapter_ids[0], [], claims=[], questions=[])
    r = _export(as_alice, project)
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["coverage_manifest"]["generated_count"] == 0
    assert job["coverage_manifest"]["missing_count"] == 2
    text = _texts(Document(_job_row(job["id"]).file_path))
    assert text.count("本章待编写") == 2


# ---------------------------------------------------------------------------
# 3. 权限 / 模式 / 审计 / 重复导出 / 只读
# ---------------------------------------------------------------------------


def test_export_requires_owner_and_project_member(as_alice, as_bob, as_carol, project):
    _chapters(project, 2)

    assert _export(as_bob, project).status_code == 403
    assert _export(as_carol, project).status_code == 403

    _add_member(project, role="reviewer")
    assert _export(as_bob, project).status_code == 403, "reviewer 不能导出"

    ok = _export(as_alice, project)
    assert ok.status_code == 201
    job = ok.json()

    assert as_bob.get(job["download_url"]).status_code == 403
    assert as_carol.get(job["download_url"]).status_code == 403
    assert as_alice.get(job["download_url"]).status_code == 200

    unknown = "00000000-0000-4000-8000-0000000000ff"
    assert as_alice.get(f"/api/v1/exports/{unknown}/download").status_code == 404
    assert as_alice.get("/api/v1/projects/" + unknown + "/exports").status_code == 403


def test_reviewed_sample_and_invalid_mode_are_refused(as_alice, project):
    _chapters(project, 2)
    r = _export(as_alice, project, mode="reviewed_sample")
    assert r.status_code == 422
    assert r.json()["code"] == "EXPORT_MODE_UNSUPPORTED"

    r = _export(as_alice, project, mode="formal_bid")
    assert r.status_code == 422
    assert r.json()["code"] == "EXPORT_MODE_INVALID"

    assert as_alice.get(f"/api/v1/projects/{project}/exports").json()["total"] == 0


def test_export_without_outline_returns_409(as_alice, project):
    r = _export(as_alice, project)
    assert r.status_code == 409
    assert r.json()["code"] == "NO_OUTLINE"


def test_repeated_export_creates_new_files_and_audit(as_alice, project):
    _chapters(project, 2)
    first = _export(as_alice, project).json()
    second = _export(as_alice, project).json()
    assert first["id"] != second["id"]

    row1, row2 = _job_row(first["id"]), _job_row(second["id"])
    assert row1.file_path != row2.file_path
    assert row1.sha256 != row2.sha256, "不同导出应生成不同文件，不覆盖旧文件"
    assert open(row1.file_path, "rb").read()
    assert open(row2.file_path, "rb").read()

    listing = as_alice.get(f"/api/v1/projects/{project}/exports").json()
    assert listing["total"] == 2
    assert {item["id"] for item in listing["items"]} == {first["id"], second["id"]}

    events = _audits("project.export")
    mine = [e for e in events if str(e.object_id) == project]
    assert len(mine) == 2
    detail = mine[0].detail or {}
    assert detail["mode"] == "review_draft"
    assert detail["non_official"] is True
    assert detail["export_id"] in (first["id"], second["id"])

    # 下载也留痕
    as_alice.get(first["download_url"])
    downloads = _audits("project.export.download")
    assert any(str(e.object_id) == first["id"] for e in downloads)


def test_export_is_read_only(as_alice, project):
    chapter_ids = _chapters(project, 2)
    source_id = _block(project, "招标文件原文：综合治理河长21.50km。", page=3)
    _revision(project, chapter_ids[0], _blocks(source_id), claims=_claims(source_id))

    db = SessionLocal()
    before_chapters = db.query(Chapter).filter(Chapter.project_id == UUID(project)).count()
    before_revisions = db.query(ChapterRevision).filter(ChapterRevision.chapter_id.in_(
        [UUID(x) for x in chapter_ids]
    )).count()
    before_content = db.query(ChapterRevision).filter(
        ChapterRevision.chapter_id == UUID(chapter_ids[0])
    ).first().content_json
    db.close()

    assert _export(as_alice, project).status_code == 201

    db = SessionLocal()
    after_chapters = db.query(Chapter).filter(Chapter.project_id == UUID(project)).count()
    after_revisions = db.query(ChapterRevision).filter(ChapterRevision.chapter_id.in_(
        [UUID(x) for x in chapter_ids]
    )).count()
    after_content = db.query(ChapterRevision).filter(
        ChapterRevision.chapter_id == UUID(chapter_ids[0])
    ).first().content_json
    db.close()

    assert before_chapters == after_chapters == 2
    assert before_revisions == after_revisions == 1
    assert before_content == after_content


def test_reviewer_can_not_list_exports(as_alice, as_bob, project):
    _chapters(project, 1)
    _add_member(project, role="reviewer")
    assert as_bob.get(f"/api/v1/projects/{project}/exports").status_code == 403
    assert as_alice.get(f"/api/v1/projects/{project}/exports").status_code == 200
