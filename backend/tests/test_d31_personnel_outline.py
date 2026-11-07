from app.services.chapter_plan import _section_point, _merge_llm


def test_personnel_design_title_does_not_get_engineering_scheme_instructions():
    point = _section_point('拟投入的勘察设计人员', None)
    assert '完整人员清单' in point and '逐人' in point
    assert '总体布置' not in point


def test_complete_skill_outline_refines_points_without_adding_duplicate_sections():
    rules = [{'title': '人员名单', 'point': '完整名单'}, {'title': '专业分工', 'point': '接口'}, {'title': '投入安排', 'point': '阶段'}]
    raw = [{'title': '人员名单', 'point': '依据原表逐人列明'}, {'title': '人员配置总体方案', 'point': '再次说明人数'}]
    result, warnings = _merge_llm(raw, rules, set(), allow_extra=False)
    assert [r['title'] for r in result] == [r['title'] for r in rules]
    assert result[0]['point'] == '依据原表逐人列明'
    assert warnings


def test_other_chapter_outlines_can_still_expand_by_default():
    rules = [{'title': '输入', 'point': '资料'}, {'title': '方法', 'point': '分析'}, {'title': '成果', 'point': '提交'}]
    result, _ = _merge_llm([{'title': '特殊风险', 'point': '具体对策'}], rules, set())
    assert result[-1]['title'] == '特殊风险'
