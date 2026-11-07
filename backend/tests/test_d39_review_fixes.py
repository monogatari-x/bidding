"""D39 回归：修复路径 claim 去重（真实 professional_repair.repair 调用链）、
applied 语义、指标卡年份归属、水能理论/可开发配对检查。

P1 的用例不测 `_ensure_unique_claim_ids` 纯函数（D37 已覆盖），而是走
`professional_repair.repair()` 的完整流程：chapter_repair.repair_overview →
review_sidecars.invalidate → `_ensure_unique_claim_ids` → 写出 revision 内容。
除权限、证据解析、模型调用外不做替换，确保 D38 的“报了重编号但重复仍在”能被拦住。
"""
from copy import deepcopy
import hashlib
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.models import ChapterRevision
from app.services import chapter_generation as cg
from app.services import docx_export as de
from app.services import professional_repair
from app.services import regional_indicators as ri


# ---------------------------------------------------------------------------
# P1/P2：professional_repair.repair 真实调用链的测试夹具
# ---------------------------------------------------------------------------


class _FakeQuery:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return self.rows

    def first(self):
        return self.rows[0] if self.rows else None


class _FakeRepairDB:
    """只实现 repair() 用到的读写：get/query/add/flush。"""

    def __init__(self, base, chapter, project, facts=()):
        self.base = base
        self.chapter = chapter
        self.project = project
        self.facts = list(facts)
        self.added = []

    def get(self, model, key):
        if model is ChapterRevision:
            return self.base
        if getattr(model, "__name__", "") == "Chapter":
            return self.chapter
        if getattr(model, "__name__", "") == "Project":
            return self.project
        return None

    def query(self, model):
        if model is ChapterRevision:
            return _FakeQuery([getattr(self, 'head', self.base)])
        return _FakeQuery(self.facts)

    def add(self, row):
        self.added.append(row)

    def flush(self):
        return None


def _source(text, source_id):
    return SimpleNamespace(
        id=source_id,
        text=text,
        document_version_id=uuid4(),
        content_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


def _base_revision(text, source_id, claims):
    revision_id = uuid4()
    return SimpleNamespace(
        id=revision_id,
        chapter_id=uuid4(),
        tenant_id=uuid4(),
        revision=7,
        needs_recheck=False,
        source_state="ready",
        content_json={"blocks": [{"id": "b1", "type": "paragraph", "text": text}], "claims": claims},
        input_snapshot={
            "as_of": "2026-01-14",
            "fact_revision_ids": [],
            "source_block_ids": [source_id],
            "skill_versions": {},
            "skill_content_hash": "test-hash",
        },
        issues=[],
        open_questions=[],
        sub_outline={},
    )


def _skill_root():
    from pathlib import Path

    return {
        "name": "water_design_v1",
        "version": "test",
        "content_hash": "test-hash",
        "root": Path(__file__).resolve().parents[1] / "skills" / "water_design_v1",
        "system": "",
        "chapters": {"overview": {"key": "overview", "title": "工程概况",
            "keywords": ["工程概况"], "content": "直接陈述区域与工程事实。"}},
        "files": {},
    }


def _claim(claim_id, text, source_id):
    return {
        "id": claim_id,
        "block_id": "b1",
        "quote": text,
        "quote_type": "verbatim",
        "claim_type": "regional_background",
        "source_ids": [source_id],
        "fact_refs": [],
    }


def test_p1_duplicate_claims_are_renumbered_in_persisted_content(monkeypatch):
    """D38 rev36 形态：修复后 2 条 claim 同 id，必须落盘为唯一 id。"""
    text = "工程河段已建护岸，局部岸坡冲刷。"

    def claims_factory(sid, block_text):
        return [_claim("s1claims19", block_text, sid), _claim("s1claims19", block_text, sid)]

    revision, db = _run_repair_with_claims(
        monkeypatch, text=text, new_text="工程河段已建护岸，局部岸坡冲刷明显。",
        claims_factory=claims_factory,
        findings={"b1": "补充现状问题描述"},
    )
    content_claims = revision.content_json["claims"]
    assert [claim["id"] for claim in content_claims] == ["s1claims19", "s1claims19__dup2"]
    assert len(content_claims) == 2  # 去重不得删除有效 claim
    issues = [issue for issue in revision.issues if issue.get("code") == "CLAIM_ID_DUPLICATED"]
    assert len(issues) == 1
    assert issues[0]["status"] == "applied"
    detail = issues[0]["detail"]["duplicates"]
    assert [row["new_id"] for row in detail] == ["s1claims19__dup2"]
    # issue 描述的重编号必须与存储内容一致，不得虚报。
    assert detail[0]["new_id"] in {claim["id"] for claim in content_claims}
    assert detail[0]["original_id"] in {claim["id"] for claim in content_claims}


def test_p1_unique_claims_raise_no_duplicate_issue(monkeypatch):
    text = "工程河段已建护岸，局部岸坡冲刷。"

    def claims_factory(sid, block_text):
        return [_claim("c1", block_text, sid), _claim("c2", block_text, sid)]

    revision, _ = _run_repair_with_claims(
        monkeypatch, text=text, new_text="工程河段已建护岸，局部岸坡冲刷明显。",
        claims_factory=claims_factory,
        findings={"b1": "补充现状问题描述"},
    )
    assert [claim["id"] for claim in revision.content_json["claims"]] == ["c1", "c2"]
    assert not [issue for issue in revision.issues if issue.get("code") == "CLAIM_ID_DUPLICATED"]


def _run_repair_with_claims(monkeypatch, *, text, new_text, claims_factory, findings,
                            newer_head_id=None,expected_latest_revision_id=None,move_head_during_call=False):
    """在 _run_repair 基础上，用运行期生成的 source id 构造 claims。"""
    source_id = str(uuid4())
    evidence = [_source(new_text, source_id)]
    base = _base_revision(text, source_id, claims_factory(source_id, text))
    chapter = SimpleNamespace(
        id=base.chapter_id,
        project_id=uuid4(),
        archived=False,
        title="工程概况",
        section_key=None,
        objective="写清区域与工程事实",
    )
    project = SimpleNamespace(
        id=chapter.project_id, name="测试项目", summary="", service_stage="初步设计"
    )
    db = _FakeRepairDB(base, chapter, project)
    if newer_head_id:
        db.head=SimpleNamespace(id=newer_head_id,revision=base.revision+1)

    monkeypatch.setattr(professional_repair, "require_project_access", lambda *a, **k: None)
    monkeypatch.setattr(
        professional_repair.cg, "_resolve_evidence", lambda *a, **k: (deepcopy(evidence), [])
    )
    monkeypatch.setattr(
        professional_repair.cg, "_filter_sourced_records", lambda *a, **k: ([], [])
    )
    monkeypatch.setattr(
        professional_repair.cg, "_document_titles",
        lambda *a, **k: {source_id: "授权参考：某工程概况"},
    )
    monkeypatch.setattr(professional_repair.skills, "load_skill", lambda *a, **k: _skill_root())
    monkeypatch.setattr(
        professional_repair, "AnthropicCompatClient",
        lambda *a, **k: SimpleNamespace(model="deepseek-v4.1-flash"),
    )

    def fake_call(client, system, prompt, validate, **kwargs):
        if move_head_during_call:
            db.head=SimpleNamespace(id=uuid4(),revision=base.revision+2)
        data = {
            "blocks": [{"id": "b1", "type": "paragraph", "text": new_text}],
            "claims": claims_factory(source_id, new_text),
        }
        validate(data)
        return data, {"input_tokens": 1, "output_tokens": 1, "retries": 0}

    monkeypatch.setattr(professional_repair.cg, "_call_json", fake_call)
    revision = professional_repair.repair(
        db,
        SimpleNamespace(id=uuid4(), tenant_id=base.tenant_id),
        base.id,
        "unused-skill-root",
        findings,
        expected_latest_revision_id=expected_latest_revision_id,
    )
    return revision, db


def test_p1_old_stale_list_binding_reproduces_the_d38_bug(monkeypatch):
    """对照证据：若把重编号仍施加在 invalidate 之前的旧列表上，存储内容保持重复。

    这一段直接复刻修复前的两条语句（不经过 repair），证明本测试夹具能区分修前/修后；
    当前实现走 content['claims']，故同一夹具下内容唯一。
    """
    from app.services import review_sidecars

    text = "工程河段已建护岸，局部岸坡冲刷。"
    claims = [_claim("c1", text, "s1"), _claim("c1", text, "s1")]
    content = {"blocks": [{"id": "b1", "type": "paragraph", "text": text}], "claims": claims}
    stale_claims = content["claims"]

    new_content, _, issues, _ = review_sidecars.invalidate(
        content, [], [], [], "base-id"
    )
    cg._ensure_unique_claim_ids(stale_claims, issues)  # 修复前写法：仍操作旧列表

    assert [claim["id"] for claim in stale_claims] == ["c1", "c1__dup2"]
    # 但待写入内容是 deepcopy，仍是重复 → 与 D38 现象一致。
    assert [claim["id"] for claim in new_content["claims"]] == ["c1", "c1"]


def test_p2_unchanged_target_block_is_not_marked_applied(monkeypatch):
    text = "工程河段已建护岸，局部岸坡冲刷。"
    revision, _ = _run_repair_with_claims(
        monkeypatch, text=text, new_text=text,  # 模型返回相同文本
        claims_factory=lambda sid, block_text: [_claim("c1", block_text, sid)],
        findings={"b1": "补充现状问题描述"},
    )
    issue = next(issue for issue in revision.issues if issue.get("code") == "PROFESSIONAL_REVIEW")
    assert issue["status"] == "found"
    assert issue["detail"]["no_change_this_round"] is True
    assert "本轮定向修复未改变该块内容" in issue["summary"]
    assert de._issue_disposition(issue) == ""  # 附录不得显示“已执行修改”
    assert revision.input_snapshot["professional_review"]["changed"] == []


def test_p2_changed_target_block_is_marked_applied(monkeypatch):
    text = "工程河段已建护岸，局部岸坡冲刷。"
    revision, _ = _run_repair_with_claims(
        monkeypatch, text=text, new_text="工程河段已建护岸，局部岸坡冲刷明显。",
        claims_factory=lambda sid, block_text: [_claim("c1", block_text, sid)],
        findings={"b1": "补充现状问题描述"},
    )
    issue = next(issue for issue in revision.issues if issue.get("code") == "PROFESSIONAL_REVIEW")
    assert issue["status"] == "applied"
    assert "no_change_this_round" not in issue.get("detail", {})
    assert de._issue_disposition(issue) == "已执行修改，待复核"
    assert revision.input_snapshot["professional_review"]["changed"] == ["b1"]


# ---------------------------------------------------------------------------
# P3：指标卡年份归属
# ---------------------------------------------------------------------------


def _extract_one(text, fallback=None):
    rows = [item for item in ri._extract(text, fallback_year=fallback) if item["label"] == "水能可开发量"]
    assert len(rows) == 1, rows
    return rows[0]


def test_p3_unrelated_neighbour_sentence_year_is_not_taken():
    text = (
        "境内水资源蕴藏量大，可供开发水电资源约70万千瓦。"
        "风电、光伏、生物质发电等新能源产业正规划开发。"
        "2016年列入国家重点生态功能区，有某省级自然保护区。"
    )
    assert _extract_one(text)["year"] is None
    # 未标注时仍可用来源统计年，但不得用发布日冒充。
    assert _extract_one(text, fallback="2024")["year"] == "2024"


def test_p3_unrelated_previous_comma_clause_year_is_not_taken():
    text = "2016年列入国家重点生态功能区，可供开发水电资源约70万千瓦。"
    assert _extract_one(text)["year"] is None


def test_p3_same_clause_year_is_taken():
    assert _extract_one("2025年可供开发水电资源约70万千瓦。")["year"] == "2025"


def test_p3_time_adjunct_clause_year_is_taken():
    text = "至2010年底，某县土地总面积2256.56平方公里。"
    area = [item for item in ri._extract(text) if item["label"] == "县域面积"][0]
    assert area["year"] == "2010"


def test_p3_data_era_clause_year_is_taken():
    text = "据截至2010年底的水利资源资料，全县水能理论蕴藏量64.16万千瓦。"
    theory = [item for item in ri._extract(text) if item["label"] == "水能理论蕴藏量"][0]
    assert theory["year"] == "2010"


def test_p3_bracket_year_immediately_after_value_is_taken():
    assert _extract_one("可供开发水电资源约70万千瓦（2015年）。")["year"] == "2015"


def test_p3_indicator_card_reports_missing_year_instead_of_neighbour_year():
    text = (
        "境内水资源蕴藏量大，可供开发水电资源约70万千瓦。"
        "2016年列入国家重点生态功能区。"
    )
    card = ri.build_indicator_card(
        [SimpleNamespace(id="b1", text=text)],
        {"b1": "公开检索：某县人民政府·某县县情简介"},
        [{"id": "p1", "title": "某县县情简介", "org": "某县人民政府", "stat_year": ""}],
        {"b1": "public:p1"},
    )
    group = next(g for g in card["groups"] if g["indicator"] == "水能可开发量")
    assert group["selected"]["value"] == "70"
    assert group["selected"]["year"] is None  # 未标注，不得标成邻近的 2016


# ---------------------------------------------------------------------------
# P4：水能理论蕴藏量 / 可开发量配对检查
# ---------------------------------------------------------------------------


def _codes(blocks):
    return [issue["code"] for issue in ri.detect_inconsistent_values(blocks)]


def _paragraph(block_id, text):
    return {"id": block_id, "type": "paragraph", "text": text}


def test_p4_county_developed_greater_than_theory_is_flagged():
    blocks = [
        _paragraph("s1b38", "全县水能理论蕴藏量64.16万千瓦，水能可开发量70万千瓦。")
    ]
    issues = ri.detect_inconsistent_values(blocks)
    parity = [issue for issue in issues if issue["code"] == "POWER_PARITY_INCONSISTENT"]
    assert len(parity) == 1
    issue = parity[0]
    assert issue["severity"] == "major"
    assert issue["detail"]["object"] is None
    assert {row["block_id"] for row in issue["detail"]["occurrences"]} == {"s1b38"}


def test_p4_legal_county_pair_is_not_flagged():
    blocks = [
        _paragraph("b1", "全县水能理论蕴藏量64.16万千瓦，可开发量17.93万千瓦。")
    ]
    assert _codes(blocks) == []


def test_p4_per_river_pairs_are_checked_per_object():
    blocks = [
        _paragraph(
            "b1",
            "甲河水能理论蕴藏量为9.07万千瓦，可开发量3.624万千瓦；"
            "乙河水能理论蕴藏量为23.314万千瓦，可开发量5.026万千瓦；"
            "丙河水能理论蕴藏量为23.123万千瓦，可开发量8.291万千瓦。",
        )
    ]
    assert _codes(blocks) == []


def test_p4_one_river_pair_is_legal_and_mismatch_still_flagged_for_that_object():
    legal = [_paragraph("b1", "越西河水能理论蕴藏量为23.314万千瓦，可开发量5.026万千瓦。")]
    assert _codes(legal) == []
    bad = [_paragraph("b2", "越西河水能理论蕴藏量为5.026万千瓦，可开发量23.314万千瓦。")]
    issues = ri.detect_inconsistent_values(bad)
    parity = [issue for issue in issues if issue["code"] == "POWER_PARITY_INCONSISTENT"]
    assert parity and parity[0]["detail"]["object"] == "越西河"


def test_p4_cross_caliber_intro_phrase_in_same_paragraph_is_prompted():
    blocks = [
        _paragraph(
            "s1b38",
            "全县水能理论蕴藏量64.16万千瓦，境内可供开发水电资源约70万千瓦。",
        )
    ]
    codes = _codes(blocks)
    assert "POWER_CALIBER_MIXED" in codes
    mixed = next(
        issue for issue in ri.detect_inconsistent_values(blocks) if issue["code"] == "POWER_CALIBER_MIXED"
    )
    assert mixed["severity"] == "major"
    assert mixed["detail"]["block_id"] == "s1b38"


def test_p4_same_sentence_same_year_cross_caliber_is_not_prompted():
    blocks = [
        _paragraph(
            "b1",
            "2010年全县水能理论蕴藏量64.16万千瓦，2010年可供开发水电资源17.93万千瓦。",
        )
    ]
    assert "POWER_CALIBER_MIXED" not in _codes(blocks)


def test_p4_detection_does_not_rewrite_blocks():
    blocks = [
        _paragraph("s1b38", "全县水能理论蕴藏量64.16万千瓦，水能可开发量70万千瓦。")
    ]
    original = deepcopy(blocks)
    ri.detect_inconsistent_values(blocks)
    assert blocks == original
