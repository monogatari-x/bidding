from copy import deepcopy
from app.services import method_assets, chapter_generation as cg
import pytest


CATALOG = {'workflow': {'type': 'diagram', 'kind': 'flow', 'title': '水力工作流程'},
           'fixed': {'type': 'diagram', 'kind': 'levee_functions', 'title': '固定功能示意'}}


def raw():
    return {'id': 'b21', 'type': 'diagram', 'asset_key': 'workflow', 'caption': '水力分析流程',
            'applicability': '河道水力分析的提资与成果衔接',
            'flow': {'nodes': [{'id': 'n1', 'label': '统一断面与几何数据'},
                               {'id': 'n2', 'label': '检查边界与流态'}], 'edges': [['n1', 'n2']]}}


def test_real_nested_flow_is_equivalent_to_flat_graph_without_mutating_input():
    wrapped = raw(); before = deepcopy(wrapped)
    flat = {k: v for k, v in wrapped.items() if k != 'flow'} | wrapped['flow']
    result = method_assets.resolve(wrapped, CATALOG)
    assert result == method_assets.resolve(flat, CATALOG)
    assert wrapped == before and 'flow' not in result
    assert method_assets.validate_frozen(result)['kind'] == 'flow'
    data = {'blocks': [wrapped, {'id': 'p', 'type': 'paragraph', 'text': '按断面和边界组织水力分析。'}]}
    cg._chapter_validator(data, asset_catalog=CATALOG)
    normalized = cg._normalize_blocks(data['blocks'], [], asset_catalog=CATALOG)
    assert normalized[0]['nodes'] == wrapped['flow']['nodes']


def test_wrapper_cannot_bypass_graph_or_asset_guards():
    cases=[]
    value=raw();value['flow']['edges']=[['n1','unknown']];cases.append(value)
    value=raw();value['flow']['width']=372;cases.append(value)
    value=raw();value['nodes']=value['flow']['nodes'];cases.append(value)
    value=raw();value['asset_key']='fixed';cases.append(value)
    value=raw();value['svg']='<svg/>';cases.append(value)
    for value in cases:
        with pytest.raises(ValueError):method_assets.resolve(value,CATALOG)
    value=raw();value['url']='http://example.invalid'
    with pytest.raises(ValueError,match='请删除字段：url'):
        method_assets.resolve(value,CATALOG)
