"""D12 验收测试：按“一级章节渲染正文 + blocks 提供二级标题”的结构导出 DOCX。

覆盖：
- 只渲染一级章节（parent_id 为空），二级 Chapter 不再单独占正文小节；
- 二级标题来自一级章节正文 blocks 的 heading(level=2)，不重复输出；
- 5 个一级章节都有正文时不出现“本章待编写”；某一级无正文才写；
- 覆盖说明用 compute_coverage 实际值（评标办法 5/5、投标文件格式 6/6）；
- 引用附录 + [n] 角标 + TOC 域 + 本章待确认事项。

LLM 不参与；SQLite / PostgreSQL(bid_poc_test) 双库可跑。
"""
import hashlib
from uuid import UUID

import pytest
from docx import Document

from app.db import SessionLocal
from app.models import Chapter, ChapterRevision, ExportJob, Lot
from app.seed import TENANT_DEMO

from tests.test_d10_export import _job_row, _texts
from tests.test_d11_tender_structure import (
    EXPECTED_SCORING,
    S1_FORMAT_TEXT,
    S1_SCORING_TEXT,
    _multi_page_block,
)
from tests.test_d8_chapters import _block

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.fixture()
def project(as_alice):
    resp = as_alice.post(
        "/api/v1/projects",
        json={"name": "D12导出测试项目", "engineering_type": "river", "service_stage": "初步设计"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]

# 5 个一级章节 + 24 个二级小节；格式项 5~10 用 source 标签映射到对应小节。
CHILDREN = {
    1: [
        ("组织机构设置（框图）", None, None),
        ("岗位职责", None, None),
        ("工作机制", None, None),
        ("拟投入的勘察设计人员", "投标文件格式 第六项", None),
        ("保密保证措施", "投标文件格式 第七项", None),
    ],
    2: [
        ("工程概况", None, None),
        ("勘察设计范围与内容", None, None),
        ("勘察设计依据与工作目标", None, None),
        ("勘察设计说明和方案", "投标文件格式 第五项", None),
        ("勘察设计方案科学性与可操作性", None, None),
        ("勘察设备配置", None, None),
        ("后续服务", None, None),
    ],
    3: [
        ("质量保证体系", None, None),
        ("质量目标", None, None),
        ("质量控制措施", None, None),
        ("勘察设计安全保证措施", "投标文件格式 第八项", None),
    ],
    4: [
        ("进度计划安排及编制原则", None, None),
        ("进度计划安排的合理性", None, None),
    ],
    5: [
        ("测绘工作重点、难点", None, None),
        ("勘察工作重点、难点", None, None),
        ("设计工作重点、难点", None, None),
        ("重点、难点识别与分析", "投标文件格式 第九项", None),
        ("重点、难点应对对策", None, None),
        ("对本工程勘察设计的合理化建议", "投标文件格式 第十项", None),
    ],
}


def _make_chapter(
    pid,
    *,
    title,
    order_no,
    level=1,
    parent_id=None,
    section_key=None,
    source=None,
):
    db = SessionLocal()
    try:
        row = Chapter(
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            parent_id=UUID(parent_id) if parent_id else None,
            title=title,
            level=level,
            order_no=order_no,
            objective=f"{title}的目标说明。",
            requirement_revision_ids=[],
            target_length=1800,
            status="draft",
            archived=False,
            source=source,
            section_key=section_key,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return str(row.id)
    finally:
        db.close()


def _revision(chapter_id, blocks, *, claims=None, questions=None, issues=None):
    db = SessionLocal()
    try:
        row = ChapterRevision(
            tenant_id=TENANT_DEMO,
            chapter_id=UUID(chapter_id),
            revision=1,
            content_json={
                "blocks": blocks,
                "claims": claims or [],
                "requirement_responses": [],
            },
            input_snapshot={},
            model="stub",
            prompt_version="d12-test",
            status="draft",
            source_state="has_sources",
            issues=issues or [],
            open_questions=questions or [],
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return str(row.id)
    finally:
        db.close()


def _seed_shape(project, *, source_id=None):
    """建 5 个一级 + 24 个二级，并给每个一级写入含二级标题的正文 blocks。"""
    h1_ids = []
    for order, title in enumerate(EXPECTED_SCORING, start=1):
        h1_ids.append(
            _make_chapter(
                project,
                title=title,
                order_no=order,
                level=1,
                section_key=f"scoring:{order}",
                source=f"评标办法 2.2.4(2) 第{order}项",
            )
        )

    child_titles: dict[int, list[str]] = {}
    for index, (parent_order, children) in enumerate(CHILDREN.items()):
        parent_id = h1_ids[parent_order - 1]
        child_titles[parent_order] = []
        for child_no, (title, source, _) in enumerate(children, start=1):
            _make_chapter(
                project,
                title=title,
                order_no=child_no,
                level=2,
                parent_id=parent_id,
                section_key=f"scoring:{parent_order}:sub:{child_no}",
                source=source,
            )
            child_titles[parent_order].append(title)

    for order, chapter_id in enumerate(h1_ids, start=1):
        blocks = []
        claims = []
        for child_no, title in enumerate(child_titles[order], start=1):
            heading_id = f"b{child_no * 2 - 1}"
            para_id = f"b{child_no * 2}"
            blocks.append(
                {
                    "id": heading_id,
                    "type": "heading",
                    "level": 2,
                    "text": f"{child_no}. {title}",
                }
            )
            blocks.append(
                {
                    "id": para_id,
                    "type": "paragraph",
                    "text": f"第{order}章第{child_no}节的说明文字，用于验证正文渲染与引用角标。",
                }
            )
            if source_id:
                claims.append(
                    {
                        "id": f"c{order}-{child_no}",
                        "block_id": para_id,
                        "quote": "招标文件原文：本工程综合治理河长21.50km。",
                        "claim_type": "project_claim",
                        "source_ids": [source_id],
                        "fact_refs": [],
                    }
                )
        _revision(
            chapter_id,
            blocks,
            claims=claims,
            questions=[
                {
                    "question": f"第{order}章待确认事项（测试）。",
                    "category": "missing_fact",
                    "severity": "minor",
                }
            ],
            issues=[
                {
                    "code": "TEST_ISSUE",
                    "severity": "minor",
                    "block_id": blocks[0]["id"],
                    "message": f"第{order}章校验问题（测试）。",
                }
            ],
        )
    return h1_ids


def _create_lot(project):
    db = SessionLocal()
    try:
        db.add(
            Lot(
                tenant_id=TENANT_DEMO,
                project_id=UUID(project),
                code="A",
                name="A 标段",
                status="active",
            )
        )
        db.commit()
    finally:
        db.close()


def test_export_renders_level1_only_with_block_headings(as_alice, project):
    _multi_page_block(project, {2: S1_SCORING_TEXT, 3: S1_FORMAT_TEXT})
    source_id = _block(project, "招标文件原文：本工程综合治理河长21.50km。", page=7)
    _seed_shape(project, source_id=source_id)
    _create_lot(project)

    resp = as_alice.post(f"/api/v1/projects/{project}/exports", json={"mode": "review_draft"})
    assert resp.status_code == 201, resp.text
    job = resp.json()
    manifest = job["coverage_manifest"]

    assert job["file_name"].endswith(".docx")
    assert "D12导出测试项目" in job["file_name"]
    assert "审阅草稿" in job["file_name"]
    assert manifest["non_official"] is True
    assert manifest["render_mode"] == "level1"
    assert manifest["chapter_total"] == 5
    assert manifest["active_chapter_total"] == 29
    assert manifest["subsection_total"] == 24
    assert manifest["generated_count"] == 5
    assert manifest["missing_count"] == 0
    assert manifest["structure_scoring_total"] == 5
    assert manifest["structure_scoring_covered"] == 5
    assert manifest["structure_format_total"] == 6
    assert manifest["structure_format_covered"] == 6
    assert manifest["citation_count"] >= 1
    assert manifest["word_count"] > 0

    row = _job_row(job["id"])
    assert row is not None
    data = open(row.file_path, "rb").read()
    assert hashlib.sha256(data).hexdigest() == job["sha256"]
    assert job["size_bytes"] == len(data)

    doc = Document(row.file_path)
    paragraphs = doc.paragraphs
    h1 = [p.text for p in paragraphs if p.style.name == "Heading 1"]
    h2 = [p.text for p in paragraphs if p.style.name == "Heading 2"]
    assert len(h1) == 5, h1
    for order, title in enumerate(EXPECTED_SCORING, start=1):
        assert f"第{order}章 {title}" in h1
    assert len(h2) >= 15, h2
    # 24 个二级标题均来自一级正文 blocks；再加 5 个“本章待确认事项”
    assert len(h2) == 24 + 5, h2
    assert h2.count("本章待确认事项") == 5

    text = _texts(doc)
    assert "本章待编写" not in text
    assert "本次覆盖范围说明" in text
    assert "评标办法 5 个评分项，已覆盖 5；投标文件格式 6 项，已覆盖 6" in text
    assert "技术标评分项覆盖" in text
    assert "商务/资信" in text and "报价" in text and "评标规则" in text
    assert "附录：引用来源（审阅草稿）" in text
    assert "测试招标文件7.pdf" in text
    assert "第 7 页" in text
    assert "本章待确认事项" in text
    assert "第1章待确认事项（测试）" in text
    assert "第1章校验问题（测试）" in text
    assert "项目名称：D12导出测试项目" in text
    assert "标段：A 标段" in text
    assert "TOC" in doc.element.body.xml
    assert 'TOC \\o "1-3"' in doc.element.body.xml

    # 每个二级标题只在 Heading 2 中出现一次：证明没有把二级 Chapter 再当独立小节输出
    for children in CHILDREN.values():
        for title, _, _ in children:
            matched = [item for item in h2 if item.endswith(title)]
            assert len(matched) == 1, (title, matched)

    # 正文段落（非空、Body 样式）数量 > 0
    body_paragraphs = [
        p for p in paragraphs if p.style.name == "Body" and p.text.strip()
    ]
    assert len(body_paragraphs) >= 24

    # 引用角标存在
    superscripts = [
        run.text
        for p in paragraphs
        for run in p.runs
        if run.font.superscript and "[1]" in run.text.replace('\u2060','')
    ]
    assert superscripts, "正文应带 [n] 角标"

    dl = as_alice.get(job["download_url"])
    assert dl.status_code == 200
    assert dl.headers["content-type"].startswith(DOCX_MIME)
    assert hashlib.sha256(dl.content).hexdigest() == job["sha256"]


def test_export_child_chapter_is_not_rendered_standalone(as_alice, project):
    parent_with_body = _make_chapter(
        project, title="有正文的一级章节", order_no=1, level=1
    )
    _make_chapter(project, title="无正文的一级章节", order_no=2, level=1)
    child_id = _make_chapter(
        project,
        title="二级小节",
        order_no=1,
        level=2,
        parent_id=parent_with_body,
    )
    _revision(
        parent_with_body,
        [
            {"id": "b1", "type": "heading", "level": 2, "text": "1. 二级小节"},
            {"id": "b2", "type": "paragraph", "text": "一级章节正文。"},
        ],
    )
    _revision(
        child_id,
        [
            {
                "id": "c1",
                "type": "paragraph",
                "text": "二级 Chapter 独立正文不应出现在导出文件。",
            }
        ],
    )

    resp = as_alice.post(f"/api/v1/projects/{project}/exports", json={"mode": "review_draft"})
    assert resp.status_code == 201, resp.text
    job = resp.json()
    manifest = job["coverage_manifest"]
    assert manifest["chapter_total"] == 2
    assert manifest["active_chapter_total"] == 3
    assert manifest["subsection_total"] == 1
    assert manifest["generated_count"] == 1
    assert manifest["missing_count"] == 1

    doc = Document(_job_row(job["id"]).file_path)
    text = _texts(doc)
    h1 = [p.text for p in doc.paragraphs if p.style.name == "Heading 1"]
    assert len(h1) == 2
    assert text.count("本章待编写") == 1
    assert "二级 Chapter 独立正文不应出现在导出文件" not in text
    assert "未识别到评标办法评分项" in text
    assert "本章待确认事项" not in text
