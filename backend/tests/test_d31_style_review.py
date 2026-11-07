from copy import deepcopy
import pytest
from app.services import style_lint
from app.config import Settings


@pytest.mark.parametrize('text',[
    '开挖边坡拟采用1:0.5，须结合地勘成果确认。',
    '本工程试验方案需以本阶段勘察成果为依据。',
    '新建堤防25.30km（分段合计24.29km，以澄清为准）。',
])
def test_style_fallback_does_not_remove_engineering_conditions(text):
    assert style_lint.strip_defensive_text(text)==text
    blocks=[{'id':'b','type':'paragraph','text':text}];before=deepcopy(blocks)
    for hit in style_lint.detect_defensive_statements(blocks):
        assert not style_lint.strip_defensive_unit(blocks,hit)
    assert blocks==before


def test_table_cleanup_cannot_remove_a_quantity_found_elsewhere():
    blocks=[{'id':'t','type':'table','headers':['对象','说明'],'rows':[
        ['合计','24.29km（资料依据不足，本段需重新生成。）'],['复列','24.29km']]}]
    before=deepcopy(blocks)
    for hit in style_lint.detect_defensive_statements(blocks):
        style_lint.strip_defensive_unit(blocks,hit,allow_fragment=True)
    assert '24.29' in blocks[0]['rows'][0][1]


def test_production_defaults_to_skill_generation_and_report_only_lint():
    assert Settings.model_fields['style_defensive_rewrite'].default is False
