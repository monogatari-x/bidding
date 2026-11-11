from pathlib import Path
from types import SimpleNamespace
from app.services import skills, chapter_plan

ROOT=Path(__file__).resolve().parents[1]/"skill_candidates/20261111-proposal-v161"

def test_released_overall_gap_and_hash_unchanged():
    active=skills.load_skill()
    assert active["content_hash"]=="14f97bc655ccf3ff04f16d090a7cd683d771c89c4b02a79a5b448f2767d57c6d"
    assert skills.select_chapter_guidance("项目总体方案",skill=active,section_key="content:1") is None
    assert not skills.generation_for_chapter(active,"项目总体方案",section_key="content:1")["generation_brief"]

def test_candidate_semantic_binding_and_real_prompt():
    candidate=skills.load_skill(root=ROOT)
    assert candidate["status"]=="candidate"
    for section in ["content:1","scoring:1",None]:
        g=skills.select_chapter_guidance("项目总体方案",skill=candidate,section_key=section)
        assert g["key"]=="overall"
    fragment=skills.build_prompt_fragment(candidate,"项目总体方案",section_key="content:1")
    assert "【本章专业指引：项目总体方案（overall）】" in fragment
    assert "【成稿要求】" in fragment
    assert "不固定为“输入为、方法为、成果为”三句" in fragment
    assert '【本章适用的专业方法卡：河道水力分析与水面线工作方案】' in fragment
    assert candidate['method_topics']['河道水力分析与水面线工作方案'] in fragment
    titles=chapter_plan._parse_recommended_structure(g["content"])
    assert len(titles)==4
    sections=chapter_plan._assemble(SimpleNamespace(title="项目总体方案"),titles,[],set())
    assert [x["title"] for x in sections]==titles
    assert not any("工作理解" in x["title"] for x in sections)

def test_unrelated_chapter_does_not_gain_overall_instructions():
    candidate=skills.load_skill(root=ROOT)
    assert skills.select_chapter_guidance("后续服务内容",skill=candidate)["key"]=="followup"
    assert not skills.generation_for_chapter(candidate,"完全无关标题")["generation_brief"]
