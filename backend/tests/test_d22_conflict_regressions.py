"""D22复核：披露不能覆盖错误解释，分项间不同不等于总分冲突。"""
import pytest

from app.services import consistency_rules as rules


def conflict():
    return [{"status": "conflict", "metric": "embankment_length",
             "object_label": "新建堤防（总）", "unit": "km",
             "total": {"value": "25.30"},
             "components": [{"value": "10.20"}, {"value": "14.09"}],
             "sum": "24.29", "diff": "1.01"}]


DISCLOSURE = ("新建堤防总量按25.30km控制，两段为10.20km和14.09km。"
              "两段合计24.29km，与总量相差1.01km，以澄清为准。")
BAD_ROUNDING = ("新建堤防总长25.30km，两段分别为10.20km和14.09km，"
                "合计24.29km，相差1.01km，该差异系舍入所致")


@pytest.mark.parametrize("blocks", [
    [("b1", DISCLOSURE), ("b2", BAD_ROUNDING + "。")],
    [("b1", BAD_ROUNDING + "，以澄清为准。")],
    [("b1", DISCLOSURE + "该差异系舍入所致。")],
    [("b1", "新建堤防总长25.30km，两段分别为10.20km和14.09km。"
             "两个分段10.20km与14.09km长度有差异，施工按分段开展。")],
])
def test_invalid_explanation_or_component_comparison_remains_blocked(blocks):
    issues = rules.detect_unmarked_conflicts(blocks, conflict())
    assert issues and issues[0]["severity"] == "blocker"


@pytest.mark.parametrize("text", [
    DISCLOSURE,
    DISCLOSURE + "该差异并非舍入误差。",
    DISCLOSURE + "该差异不能解释为末位精度误差。",
    DISCLOSURE + "治理河长14.07km与分段合计14.065km相差0.005km，属可能舍入。",
    DISCLOSURE + "治理河长的差异属可能舍入。",
    "本工程综合治理越西河河长14.07km，疏浚平整河道13.1km，新建堤防25.30km，"
    "基础加固0.562km，共分2段，概算按两段分别计列后汇总。新建堤防总量按25.30km控制，"
    "第1段10.20km、第2段14.09km两段原值保留并披露合计与总量的差异，商务口径不因分段计列而重复或遗漏。",
    "新建堤防总长25.30km，与分段10.20km、14.09km存在总分口径差异，以澄清为准。",
])
def test_valid_disclosure_and_other_metric_rounding_are_preserved(text):
    assert rules.detect_unmarked_conflicts([("b1", text)], conflict()) == []
