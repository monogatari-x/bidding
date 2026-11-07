"""D7 测试：招标文件章节识别 + 要求分节接口（不隐藏、不自动确认、条目总数守恒）。"""
import io
from uuid import UUID, uuid4

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

from app.db import SessionLocal
from app.models import RequirementRevision, SourceBlock
from app.seed import TENANT_DEMO
from app.services.sections import (
    build_sections_view,
    classify_heading,
    scan_pages,
)


pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))


def _make_pdf(pages: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for text in pages:
        c.setFont("STSong-Light", 12)
        c.drawString(72, 720, text)
        c.showPage()
    c.save()
    return buf.getvalue()


PDF = _make_pdf([
    "D7 cover page",
    "第一章 招标公告",
    "1.1 招标条件",
    "1.2 项目概况",
    "第二章 投标人须知",
    "2.1 投标人资格要求",
    "2.2 投标保证金",
])


def _new_project(client, name="D7合成项目"):
    r = client.post(
        "/api/v1/projects",
        json={"name": name, "engineering_type": "river", "service_stage": "初步设计"},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _upload_and_parse(client, pid):
    r = client.post(
        f"/api/v1/projects/{pid}/documents",
        files={"file": ("d7.pdf", PDF, "application/pdf")},
        data={"role": "tender", "classification": "local_only", "scope": "project_common"},
    )
    assert r.status_code == 201, r.text
    vid = r.json()["latest_version"]["id"]
    assert client.post(f"/api/v1/document-versions/{vid}/parse").status_code == 200
    db = SessionLocal()
    try:
        blocks = (
            db.query(SourceBlock)
            .filter(SourceBlock.document_version_id == UUID(vid))
            .order_by(SourceBlock.page_no)
            .all()
        )
        return {b.page_no: str(b.id) for b in blocks}
    finally:
        db.close()


def _insert_requirement(pid, quote, *, category="other", mandatory=False,
                        disqualifying=False, score=None, source_ids=None):
    db = SessionLocal()
    try:
        row = RequirementRevision(
            logical_id=uuid4(), revision=1, tenant_id=TENANT_DEMO, project_id=UUID(pid),
            scope_type="project_common", category=category, quote=quote, score=score,
            mandatory=mandatory, is_disqualifying=disqualifying,
            source_ids=source_ids or [], status="candidate",
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return str(row.id)
    finally:
        db.close()


# ---------------- 标题识别 ----------------

def test_classify_heading_variants():
    assert classify_heading("第一章 招标公告（适用于公开招标、未进行资格预审）") == (
        "chapter", "第一章 招标公告（适用于公开招标、未进行资格预审）"
    )
    assert classify_heading("第1章 招标公告") == ("chapter", "第1章 招标公告")
    assert classify_heading("第一节 通用合同条款") == ("section", "第一节 通用合同条款")
    assert classify_heading("1.4 投标人资格要求（适用于未进行资格预审的）") == (
        "clause", "1.4 投标人资格要求（适用于未进行资格预审的）"
    )
    # 前附表“条款名 + 值”同行：只保留条款名
    assert classify_heading("2.1 构成招标文件的其他资料 补遗、澄清等相关文件（如有）") == (
        "clause", "2.1 构成招标文件的其他资料"
    )
    # 三级条款属于条款正文，不另开节
    assert classify_heading("1.4.1 投标人资质条件、能力、信誉") is None
    # 目录行、正文引用、长句都不是标题
    assert classify_heading("第一章 招标公告 ............................................ 5") is None
    assert classify_heading(
        "第三章“评标办法”前附表应列明全部评审因素和评审标准，并在本章前附表标明投标"
    ) is None
    assert classify_heading("第 3.5.1 项规定的有关证明和证件内容不完整或字") is None
    assert classify_heading("1.1 本招标项目威远县越溪河防洪治理工程已由威远县水利局审批") is None


def test_scan_pages_chapter_and_section_levels():
    pages = {
        1: "使用说明",
        2: "第一章 招标公告",
        3: "1.1 招标条件\n正文",
        4: "1.2 项目概况\n正文",
        5: "第二章 合同条款",
        6: "第一节 通用合同条款",
        7: "1.1 词语定义\n正文",
        8: "第二节 专用合同条款",
    }
    mapping = scan_pages(pages)
    # 章前内容 → 未分节
    assert mapping[1].key == "unmapped" and mapping[1].chapter == "未分章"
    # 无“节”的章按 X.Y 条款分组
    assert mapping[2].section_title == ""  # 章标题页本身先归章级
    assert mapping[3].section_title == "1.1 招标条件"
    assert mapping[4].section_title == "1.2 项目概况"
    # 有“第X节”的章按节分组，节内 X.Y 不再另开节
    assert mapping[6].section_title == "第一节 通用合同条款"
    assert mapping[7].section_title == "第一节 通用合同条款"
    assert mapping[8].section_title == "第二节 专用合同条款"
    # 章信息始终保留
    assert mapping[7].chapter == "第二章 合同条款"


def test_scan_no_headings_all_unmapped():
    mapping = scan_pages({1: "只有正文，没有章节标题。", 2: "仍是正文"})
    assert all(p.chapter == "未分章" for p in mapping.values())


def test_build_sections_view_keeps_every_item():
    from app.services.sections import SectionRef

    ref = SectionRef("k1", "第一章", "1.1 A", 1000, 1)
    items = [
        {"id": "a", "source_ids": ["b1"], "source_pages": [1], "category": "other",
         "is_disqualifying": False, "mandatory": False},
        {"id": "b", "source_ids": ["missing"], "source_pages": [], "category": "scoring",
         "is_disqualifying": False, "mandatory": False},
    ]
    view = build_sections_view(items, {"b1": ref})
    assert view["summary"]["raw"] == 2
    assert view["summary"]["critical"] == 1
    assert view["summary"]["unmapped"] == 1
    assert sum(s["item_count"] for s in view["sections"]) == 2
    assert view["sections"][-1]["chapter"] == "未分章"


# ---------------- API：按章节分组 ----------------

def test_sections_view_api_grouping(as_alice):
    pid = _new_project(as_alice, "D7分节API")
    blocks = _upload_and_parse(as_alice, pid)  # 1..7 页

    r1 = _insert_requirement(pid, "第一章要求：招标公告内容", source_ids=[blocks[2]])
    r2 = _insert_requirement(
        pid, "1.1 招标条件：独立法人资格", category="eligibility", mandatory=True,
        disqualifying=True, source_ids=[blocks[3]],
    )
    r3 = _insert_requirement(pid, "1.2 项目概况：综合治理河长", source_ids=[blocks[4]])
    r4 = _insert_requirement(
        pid, "2.1 资格要求：资质等级", category="scoring", score="10",
        source_ids=[blocks[6]],
    )
    r5 = _insert_requirement(
        pid, "2.2 投标保证金：10000 元", category="eligibility", mandatory=True,
        source_ids=[blocks[7]],
    )
    # 跨页要求：source_ids 第一个块在第 7 页 → 归 2.2
    r6 = _insert_requirement(pid, "跨页要求：保证金与资格", source_ids=[blocks[7], blocks[3]])
    # 同一页第二条要求 → 与 r2 同节
    r8 = _insert_requirement(pid, "1.1 招标条件的补充说明", source_ids=[blocks[3]])
    # 无来源页 → 未分节
    r7 = _insert_requirement(pid, "没有来源页的要求")

    res = as_alice.get(f"/api/v1/projects/{pid}/requirements?view=sections")
    assert res.status_code == 200, res.text
    data = res.json()
    summary = data["summary"]
    assert summary == {"raw": 8, "sections": 6, "critical": 3, "unmapped": 1}
    assert sum(s["item_count"] for s in data["sections"]) == 8  # 无条目丢失

    by_title = {s["section_title"]: s for s in data["sections"]}
    # 章级（章标题页）：只有 r1
    chapter_level = next(s for s in data["sections"] if s["chapter"] == "第一章 招标公告" and not s["section_title"])
    assert [it["id"] for it in chapter_level["items"]] == [r1]
    # 1.1 同页两条
    sec_11 = by_title["1.1 招标条件"]
    assert {it["id"] for it in sec_11["items"]} == {r2, r8}
    assert sec_11["critical_count"] == 1
    # 2.2 含跨页要求（取第一个来源块）
    sec_22 = by_title["2.2 投标保证金"]
    assert {it["id"] for it in sec_22["items"]} == {r5, r6}
    assert sec_22["critical_count"] == 1  # r5 是强制性资格；r6 普通
    # 2.1 评分项算关键项
    assert by_title["2.1 投标人资格要求"]["critical_count"] == 1
    # 未分节兜底
    unmapped = next(s for s in data["sections"] if s["section_key"] == "unmapped")
    assert [it["id"] for it in unmapped["items"]] == [r7]

    # view=full 仍是原列表，不受影响
    full = as_alice.get(f"/api/v1/projects/{pid}/requirements?view=full").json()
    assert isinstance(full, list) and len(full) == 8


def test_sections_view_outsider_forbidden(as_alice, as_bob):
    pid = _new_project(as_alice, "D7分节权限")
    assert as_bob.get(f"/api/v1/projects/{pid}/requirements?view=sections").status_code == 403
