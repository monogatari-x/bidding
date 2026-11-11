"""D54 回归：服务端无中文字体时，Word 导出不得 500（生产 2026-11-11 事故）。

生产容器是精简 Linux 镜像，没有 /usr/share/fonts，而图示渲染原先硬编码
C:/Windows/Fonts/msyh.ttc，导致 POST /projects/{id}/exports 抛
RuntimeError('组织框图需要支持中文的微软雅黑字体')，整份导出失败。

修复后：字体解析跨平台（含 BIDPOC_CJK_FONT 与 backend/assets/fonts/ 兜底）；
组织框图无字体时降级为 Word 表格，方法资产图降级为文字，导出继续。
数据校验（岗位关系/流程关系非法）仍必须抛 ValueError，不得被字体降级吞掉。
"""
from uuid import UUID

import pytest
from docx import Document

from app.db import SessionLocal
from app.models import ChapterRevision
from app.services import fonts
from app.services.docx_export import _render_blocks
from app.services.method_assets import digest
from app.services.docx_template import DEFAULT_TEMPLATE_PATH
from tests.test_d10_export import project, _chapters, _export, _job_row  # noqa: F401  (pytest fixtures)
from tests.test_d9_outline_and_regen import _revision


NO_FONT = lambda: None  # noqa: E731


def _org_block():
    return {
        "id": "t1",
        "type": "table",
        "caption": "表1 拟定岗位组织关系",
        "headers": ["岗位", "上级岗位", "职责"],
        "rows": [["项目经理", "无", "总体协调"], ["技术负责人", "项目经理", "技术把关"]],
    }


def _flow_block():
    asset = {
        "type": "diagram",
        "kind": "flow",
        "source": "https://example.org/method",
        "source_title": "示例方法来源",
    }
    return {
        "id": "flow",
        "type": "diagram",
        "asset": asset,
        "asset_hash": digest(asset),
        "caption": "水力分析工作流程",
        "applicability": "仅表示拟采取的方法顺序。",
        "nodes": [{"id": "a", "label": "资料核对"}, {"id": "b", "label": "边界判别"}],
        "edges": [["a", "b"]],
    }


def test_org_diagram_degrades_to_none_without_cjk_font(monkeypatch):
    from app.services.org_diagram import render_org_table

    monkeypatch.setattr(fonts, "find_cjk_font", NO_FONT)
    assert render_org_table(_org_block()) is None


def test_org_diagram_still_rejects_invalid_relations_without_font(monkeypatch):
    from app.services.org_diagram import render_org_table

    monkeypatch.setattr(fonts, "find_cjk_font", NO_FONT)
    block = {"headers": ["岗位", "上级岗位"], "rows": [["甲", "乙"], ["乙", "甲"]]}
    with pytest.raises(ValueError):
        render_org_table(block)


def test_render_blocks_falls_back_to_word_table_without_font(monkeypatch):
    monkeypatch.setattr(fonts, "find_cjk_font", NO_FONT)
    doc = Document(str(DEFAULT_TEMPLATE_PATH))

    _render_blocks(doc, [_org_block()], [], {})

    assert len(doc.tables) == 1
    table = doc.tables[0]
    assert [cell.text for cell in table.rows[0].cells][:2] == ["岗位", "上级岗位"]
    assert table.rows[1].cells[0].text == "项目经理"
    assert "拟定岗位组织关系图" not in "".join(p.text for p in doc.paragraphs)


def test_method_diagram_degrades_to_text_without_font(monkeypatch):
    from app.services.method_asset_render import diagram_text_lines, render_diagram

    monkeypatch.setattr(fonts, "find_cjk_font", NO_FONT)
    block = _flow_block()
    assert render_diagram(block) is None
    assert diagram_text_lines(block) == [
        "流程节点：资料核对 → 边界判别",
        "流程关系：资料核对→边界判别",
    ]

    doc = Document(str(DEFAULT_TEMPLATE_PATH))
    _render_blocks(doc, [block], [], {})
    text = "".join(p.text for p in doc.paragraphs)
    assert "流程节点：资料核对 → 边界判别" in text
    assert "水力分析工作流程" in text


def test_export_endpoint_survives_missing_cjk_font(monkeypatch, as_alice, project):
    """复现生产：含岗位—上级关系表的项目在无字体服务器上必须导出成功。"""
    monkeypatch.setattr(fonts, "find_cjk_font", NO_FONT)
    cid = _chapters(project, 1)[0]
    _revision(project, cid, [_org_block()])

    result = _export(as_alice, project)

    assert result.status_code == 201, result.text
    doc = Document(_job_row(result.json()["id"]).file_path)
    assert any(table.rows[0].cells[0].text == "岗位" for table in doc.tables)


def test_method_asset_endpoint_reports_missing_font_instead_of_500(monkeypatch, as_alice, project):
    monkeypatch.setattr(fonts, "find_cjk_font", NO_FONT)
    cid = _chapters(project, 1)[0]
    _revision(project, cid, [_flow_block()])
    with SessionLocal() as db:
        revision = db.query(ChapterRevision).filter_by(chapter_id=UUID(cid)).one()
        revision_id = str(revision.id)

    response = as_alice.get(f"/api/v1/chapter-revisions/{revision_id}/assets/flow.png")

    assert response.status_code == 503
    assert response.json()["code"] == "ASSET_RENDER_UNAVAILABLE"
