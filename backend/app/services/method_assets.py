"""Frozen, typed method assets. No model supplied code, URLs, formulas or geometry."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import yaml

TYPES = ('equation', 'diagram')


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def load_catalog(skill):
    if not skill or not skill['manifest'].get('method_assets'):
        return {}
    path = Path(skill['root']) / 'method_assets.yaml'
    data = yaml.safe_load(path.read_text('utf-8'))
    if data.get('schema') != 'method-assets/v1' or not isinstance(data.get('assets'), dict):
        raise ValueError('Invalid method asset catalog')
    return data['assets']


def authored_text(block):
    return '\n'.join([str(block.get('caption') or ''), str(block.get('applicability') or '')]
                     + [str(n.get('label') or '') for n in block.get('nodes', [])])


def validate_graph(nodes, edges):
    if not isinstance(nodes, list) or not 2 <= len(nodes) <= 10:
        raise ValueError('流程图需要2至10个明确节点')
    if any(not isinstance(node, dict) for node in nodes):
        raise ValueError('流程节点必须是含id和label的对象')
    ids = [n.get('id') for n in nodes]
    if any(not isinstance(i, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,15}', i) for i in ids) or len(set(ids)) != len(ids):
        raise ValueError('流程节点ID无效或重复')
    if any(not isinstance(n.get('label'), str) or not 1 <= len(n['label'].strip()) <= 24 for n in nodes):
        raise ValueError('流程节点文字应为1至24字，不能截字绘图')
    if not isinstance(edges, list) or not edges:
        raise ValueError('流程图必须显式提供关系')
    pairs = []
    for edge in edges:
        if not isinstance(edge, list) or len(edge) != 2 or any(i not in ids for i in edge) or edge[0] == edge[1]:
            raise ValueError('流程关系包含未知节点或自环')
        pairs.append(tuple(edge))
    if len(set(pairs)) != len(pairs):
        raise ValueError('流程关系重复')
    inbound = {i: 0 for i in ids}; children = {i: [] for i in ids}
    for a, b in pairs:
        inbound[b] += 1; children[a].append(b)
    roots = [i for i in ids if inbound[i] == 0]
    if len(roots) != 1:
        raise ValueError('本批流程图须有唯一入口且全部节点连通')
    queue = roots[:]; seen = []
    while queue:
        node = queue.pop(0); seen.append(node)
        for child in children[node]:
            inbound[child] -= 1
            if inbound[child] == 0: queue.append(child)
    if len(seen) != len(ids):
        raise ValueError('本批流程图不支持循环或孤立节点')
    return seen


def resolve(raw, catalog):
    allowed = {'id', 'type', 'asset_key', 'caption', 'applicability', 'nodes', 'edges'}
    key = raw.get('asset_key'); definition = catalog.get(key)
    if not definition or definition.get('type') != raw.get('type'):
        raise ValueError('未知或类型不匹配的方法资产')
    # A model may wrap the exact same typed graph in flow:{nodes,edges}.
    # Canonicalize that transport shape only; no inferred nodes, edges, source
    # values or geometry. Conflicting representations must still be rewritten.
    if 'flow' in raw:
        graph = raw['flow']
        if (definition.get('kind') != 'flow' or not isinstance(graph, dict)
                or set(graph) != {'nodes', 'edges'} or {'nodes', 'edges'} & set(raw)):
            raise ValueError('flow只能包装nodes和edges，且不得与顶层nodes/edges同时出现；固定示意不能带flow')
        raw = {k: deepcopy(v) for k, v in raw.items() if k != 'flow'} | deepcopy(graph)
    extra = set(raw) - allowed
    if extra:
        raise ValueError('方法资产不接受模型传入公式、计算结果、代码、URL或尺寸；'
                         '请删除字段：' + '、'.join(sorted(extra)) + '。仅允许：' + '、'.join(sorted(allowed)))
    if any(not isinstance(raw.get(key), str) or not raw[key].strip() for key in ('caption', 'applicability')):
        raise ValueError('方法资产必须有图题及适用条件说明')
    if len(raw['caption']) > 100 or len(raw['applicability']) > 1200:
        raise ValueError('方法资产说明过长')
    result = {k: deepcopy(v) for k, v in raw.items() if k in allowed}
    if definition.get('kind') == 'flow':
        validate_graph(raw.get('nodes'), raw.get('edges'))
    elif raw.get('nodes') or raw.get('edges'):
        raise ValueError('固定公式/功能示意不得附加自由节点或尺寸')
    result['asset'] = deepcopy(definition)
    result['asset_hash'] = digest(definition)
    return result


def validate_frozen(block):
    asset = block.get('asset')
    if not isinstance(asset, dict) or digest(asset) != block.get('asset_hash'):
        raise ValueError('方法资产快照缺失或内容已变化，禁止静默使用当前目录替换')
    if asset.get('type') != block.get('type') or asset.get('kind') not in ('formula', 'flow', 'levee_functions'):
        raise ValueError('方法资产类型不匹配')
    if asset['kind'] == 'flow': validate_graph(block.get('nodes'), block.get('edges'))
    return asset


def prompt_fragment(catalog):
    if not catalog: return ''
    return ('\n【可用方法图文资产】除原正文类型外可用equation、diagram。只选择下列asset_key，'
            '给id/type/asset_key/caption/applicability；flow另给nodes:[{id,label}]、edges:[[起点ID,终点ID]]，'
            'flow必须有2至10个节点、唯一入口、全部节点连通且无环；节点id为不重复的英文字母/数字/下划线标识，'
            'label为1至24字的完整短语，edges必须是引用真实节点id的非空二元数组；不猜关系。'
            '不得输出asset、公式源码、SVG、URL、尺寸或计算结果。'
            '公式变量、单位及出处由冻结目录装配。图题与说明写工作用途、适用工况和输入条件，'
            '工作流程直接写组织步骤；不要写“不表示已经发生”“本图仅供示意”等自证句，'
            '也不得将未确定的结构尺寸写成工程定型成果。\n'
            + json.dumps({k: {x: v[x] for x in ('type','kind','title','conditions') if x in v}
                          for k,v in catalog.items()}, ensure_ascii=False))
