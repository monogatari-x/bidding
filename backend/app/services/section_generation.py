"""逐节调用模型，统一引用标识后交给现有整章校验链。"""
from copy import deepcopy
import logging
import json
import hashlib
from pathlib import Path
from datetime import datetime, timezone
from collections import Counter
from decimal import Decimal
import re

logger = logging.getLogger(__name__)
SECTION_PROTOCOL_VERSION = "sectional-v8"

# 内部核对字段 → 正文正式展示名。数据保真校验仍按内部字段做，展示层不暴露核对命名。
DISPLAY_COLUMNS = {'原表数量': '数量', '原表用途': '用途'}


def _display_resource_table(resource):
    """把内部资源表映射成给模型的展示表；原字段名与值映射留在服务端校验。"""
    if not resource:
        return resource
    columns = list(resource.get('columns') or [])
    display = [DISPLAY_COLUMNS.get(col, col) for col in columns]
    rows = []
    for row in resource.get('rows') or []:
        rows.append({DISPLAY_COLUMNS.get(col, col): row.get(col) for col in columns})
    return {**{k: v for k, v in resource.items() if k not in ('columns', 'rows')},
            'columns': display, 'rows': rows}


def exact_resource_table_blocks(data, resource):
    """Return table blocks that reproduce the adopted resource table exactly.

    This is deliberately stricter than the aggregate check in
    ``validate_business_tables_and_bases``: only a single table whose projected
    rows equal the adopted rows may receive programmatic source binding. Extra
    model-authored columns are permitted only when the adopted projection is
    unchanged; they never receive adopted-source numbers on their own.
    """
    if not resource:
        return []
    columns = list(resource.get('columns') or [])
    display_columns = [DISPLAY_COLUMNS.get(col, col) for col in columns]

    def cell(value):
        return re.sub(r'[\s/]', '', str(value))

    expected = Counter(tuple(cell(row[col]) for col in columns)
                       for row in resource.get('rows') or [])
    matched = []
    for block in data.get('blocks') or []:
        if block.get('type') != 'table':
            continue
        headers = [str(h).strip() for h in block.get('headers') or []]
        if not all(name in headers for name in display_columns):
            continue
        actual = Counter(
            tuple(cell(row[headers.index(name)]) for name in display_columns)
            for row in block.get('rows') or []
            if isinstance(row, list) and len(row) == len(headers)
        )
        if actual == expected:
            matched.append(block)
    return matched


def validate_business_tables_and_bases(data, section):
    """只判可机械核对的完整性与原表忠实度，不宣称专业或投标验收。"""
    resource = section.get('resource_table')
    if resource:
        body = ''.join(str(b.get('text') or '') for b in data.get('blocks', []) if b.get('type') == 'paragraph')
        if any(word in body for word in ('历史回放', '原正式方案', '事实白名单', '回放采用口径')):
            raise ValueError('资源正文混入内部审阅过程。只写本次编制时点的拟投入清单及使用措施，不叙述回放、原稿或确认记录')
        columns = resource['columns']
        display_columns = [DISPLAY_COLUMNS.get(col, col) for col in columns]
        def cell(value):
            return re.sub(r'[\s/]', '', str(value))
        expected = Counter(tuple(cell(row[col]) for col in columns) for row in resource['rows'])
        actual = Counter()
        for block in data.get('blocks', []):
            if block.get('type') != 'table':continue
            headers = [str(h).strip() for h in block.get('headers', [])]
            # 正文必须使用正式展示名；内部核对字段名不得泄漏进业务表头。
            if not all(name in headers for name in display_columns):continue
            for row in block.get('rows', []):
                actual[tuple(cell(row[headers.index(name)]) for name in display_columns)] += 1
        if actual != expected:
            missing = list((expected-actual).elements())
            extra = list((actual-expected).elements())
            raise ValueError(f'资源表必须逐项完整保留，共{sum(expected.values())}项；当前匹配{sum((expected&actual).values())}项。'
                             f'缺失或被改项示例:{missing[:3]}；额外或错字段示例:{extra[:2]}。数量不添加原表未载明的单位。')
        if '岗位' in columns and '姓名' in columns:
            for block in data.get('blocks', []):
                if block.get('type') != 'paragraph':
                    continue
                # Only a complete, explicitly disjoint three-tier enumeration
                # is mechanically summed. Do not infer professional categories.
                counts = {role: int(number) for role, number in re.findall(
                    r'(?:^|[，,；;。\n])\s*(项目负责人|专业负责人|技术人员)(?:共|合计)?\s*(\d+)\s*人',
                    str(block.get('text') or ''))}
                if len(counts) == 3 and sum(counts.values()) != len(resource['rows']):
                    raise ValueError(f'人员分层计数合计{sum(counts.values())}人，与完整人员表{len(resource["rows"])}人不一致；请逐行统计，不重复计人')
    for basis in section.get('numeric_bases', []):
        required = {Decimal(str(x)) for x in [basis['total'], basis['sum'], basis['difference']]+basis['components']}
        texts = [str(b.get('text') or '') for b in data.get('blocks', []) if b.get('type') == 'paragraph']
        if not any(required <= {Decimal(n) for n in re.findall(r'\d+(?:\.\d+)?', text)}
                   and any(word in text for word in ('相差','差异','差值')) for text in texts):
            raise ValueError('工程范围说明须有一段完整交代原总量、各分段、合计、差值及已确定采用口径，不能只在内部问题单保留')


def professional_sections(skill, project, chapter):
    """按章节职责和工程类型选取已版本化的专业目录。"""
    # Profiles belong to semantic chapter cards, never to tender-specific numbers.
    if skill:
        from app.services import skills as skill_service
        guidance = skill_service.select_chapter_guidance(chapter.title, skill=skill, section_key=getattr(chapter, 'section_key', None))
        profile_file = guidance.get('section_profile_file') if guidance else None
        if profile_file:
            import yaml
            sections = yaml.safe_load((Path(skill['root']) / profile_file).read_text('utf-8'))
            if not isinstance(sections, list) or not sections or any(not isinstance(s, dict) or not s.get('title') or not s.get('point') for s in sections):
                raise ValueError('章节专业目录须为非空标题及要点列表')
            for section in sections:
                section['guide'] = '\n\n'.join(str(skill['method_topics'][t]) for t in section.get('method_topics', []))
            return sections
    if skill:
        from app.services import skills as skill_service
        guidance = skill_service.select_chapter_guidance(
            chapter.title, skill=skill, section_key=getattr(chapter, 'section_key', None))
        profile = {'org': ('organization_sections.yaml', '机构职责'),
                   'safety': ('safety_sections.yaml', '安全措施')}.get(guidance['key']) if guidance else None
        path = Path(skill['root']) / profile[0] if profile else None
        if path and path.exists():
            import yaml
            sections = yaml.safe_load(path.read_text('utf-8'))
            if (not isinstance(sections, list) or not sections
                    or any(not isinstance(s, dict) or not s.get('title') or not s.get('point') for s in sections)):
                raise ValueError(profile[1] + '专业目录须为非空标题及要点列表')
            return sections
    if skill and chapter.title.strip() in ('工程概况', '项目概况'):
        import yaml
        path = Path(skill['root']) / 'overview_sections.yaml'
        if path.exists():
            return yaml.safe_load(path.read_text(encoding='utf-8'))
    if not skill or not any(x in chapter.title for x in ('说明和', '设计方案', '技术方案')):
        return None
    import yaml
    path = Path(skill['root']) / 'professional_sections.yaml'
    if not path.exists():
        return None
    profiles = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    sections = profiles.get(project.engineering_type)
    methods_path = Path(skill['root']) / 'river_methods.yaml'
    if project.engineering_type == 'river' and sections and methods_path.exists():
        methods = yaml.safe_load(methods_path.read_text(encoding='utf-8')) or {}
        sections = [{**item, 'guide': methods.get(item['title'], '')} for item in sections]
    return sections


def merge_sections(parts):
    merged = {k: [] for k in ('blocks', 'claims', 'open_questions', 'requirement_responses')}
    responses = {}
    for index, part in enumerate(parts, 1):
        part = deepcopy(part)
        ids = {}
        for n, block in enumerate(part.get('blocks') or [], 1):
            old = block.get('id')
            if not old or old in ids:
                raise ValueError('小节正文块 ID 缺失或重复')
            ids[old] = f's{index}b{n}'
            block['id'] = ids[old]
            merged['blocks'].append(block)
        for key in ('claims', 'open_questions'):
            for n, item in enumerate(part.get(key) or [], 1):
                if item.get('block_id') and item['block_id'] not in ids:
                    raise ValueError('小节引用指向不存在的正文块')
                if item.get('block_id'):
                    item['block_id'] = ids[item['block_id']]
                item['id'] = f's{index}{key}{n}'
                merged[key].append(item)
        for item in part.get('requirement_responses') or []:
            rid = item.get('requirement_id')
            target = responses.setdefault(rid, {'requirement_id': rid, 'block_ids': [], 'coverage': 'unaddressed', 'note': ''})
            mapped = [ids[x] for x in item.get('block_ids', []) if x in ids]
            target['block_ids'].extend(mapped)
            if mapped and item.get('coverage') in ('addressed', 'partial'):
                # 分节模型不能自行宣称整条要求已完整响应。
                target['coverage'] = 'partial'
            if mapped:
                target['note'] += str(item.get('note') or '') + '\n'
    merged['requirement_responses'] = list(responses.values())
    return merged


def generate_sections(call, client, system, prompt, sections, validator, *, checkpoint_dir=None):
    parts = []
    usage = {'input_tokens': 0, 'output_tokens': 0, 'retries': 0, 'model': '', 'requested_model': getattr(client, 'model', ''), 'structure_normalizations': []}
    # 输入及模型共同绑定断点，资料/指令/技能改变后不得复用旧小节。
    digest = hashlib.sha256(json.dumps([SECTION_PROTOCOL_VERSION, system, prompt, sections, getattr(client, 'model', '')], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    directory = Path(checkpoint_dir) / digest if checkpoint_dir else None
    if directory:
        directory.mkdir(parents=True, exist_ok=True)
    def progress(state, index, title):
        from app.services.generation_runtime import progress as emit
        emit('section_generation', section=index, total_sections=len(sections), section_title=title, state=state)
        event = {'state': state, 'section': index, 'total': len(sections), 'title': title,
                 'time': datetime.now(timezone.utc).isoformat()}
        print(json.dumps(event, ensure_ascii=False), flush=True)
        if directory:
            with (directory / 'progress.jsonl').open('a', encoding='utf-8') as handle:
                handle.write(json.dumps(event, ensure_ascii=False) + '\n')
    for index, section in enumerate(sections, 1):
        def validate_part(data):
            validator(data)
            # A failing draft is regenerated by the configured model. This
            # never deletes facts or technical conditions after generation.
            for phrase in section.get('forbidden_phrases', []):
                if any(str(phrase) in json.dumps(block,ensure_ascii=False)
                       for block in data.get('blocks', [])):
                    raise ValueError('正文含本节禁止的编辑过程或免责表述：'+str(phrase)+'；请直接写事实及安排，缺项放open_questions，不能删掉必要条件后保留定值')
            for block in data.get('blocks', []):
                if block.get('type') not in ('heading', 'paragraph', 'list', 'table', 'equation', 'diagram'):
                    raise ValueError('未知正文块类型；claim必须放顶层claims数组')
            # 仅清理“原样抄入给定说明”的已知装饰，不做同义/模糊标题匹配。
            # 结构归一化保留原文日志，主题下仍必须有实质内容。
            for topic in section.get('subtopics', []):
                title, point = topic['title'], str(topic.get('point') or '')
                decorated = {f'{title}：{point}', f'{title}:{point}', f'{title}: {point}'} if point else set()
                for block in data.get('blocks', []):
                    if block.get('type') == 'heading' and block.get('level') == 3 and str(block.get('text', '')).strip() in decorated:
                        data.setdefault('_section_normalizations', []).append({
                            'block_id': block.get('id'), 'original': block['text'],
                            'canonical': title, 'reason': 'exact supplied topic instruction decoration',
                        })
                        block['text'] = title
            for block in data.get('blocks', []):
                if block.get('type') != 'table':
                    continue
                headers, rows = block.get('headers'), block.get('rows')
                if not isinstance(headers, list) or not headers or not all(str(x).strip() for x in headers):
                    raise ValueError('表格必须提供非空headers，不能只写caption')
                if not isinstance(rows, list) or not rows or any(
                    not isinstance(row, list) or len(row) != len(headers) for row in rows
                ):
                    raise ValueError('表格必须提供非空rows，且各行列数必须等于headers列数')
            validate_business_tables_and_bases(data, section)
            for key in section.get('required_assets', []):
                if not any(b.get('asset_key') == key and b.get('type') in ('equation', 'diagram') for b in data['blocks']):
                    raise ValueError('本节缺少实际方法图文资产：'+key+'，不能只在段落中说将来提供')
            if not section.get('strict_structure'):
                return
            headings = [b for b in data.get('blocks', []) if b.get('type') == 'heading']
            top = [str(b.get('text', '')).strip() for b in headings if b.get('level') == 2]
            if top != [section['title']]:
                raise ValueError(f"本节只能有一个二级标题且必须为 {section['title']}，不得重写全章")
            if any(b.get('level', 3) > 2 and b.get('text') == section['title'] for b in headings):
                raise ValueError('三级标题不得重复本节二级标题')
            required = [s['title'] for s in section.get('subtopics', [])]
            actual = {str(b.get('text', '')).strip() for b in headings if b.get('level') == 3}
            missing = [title for title in required if title not in actual]
            if missing:
                raise ValueError('缺少本专业必须展开的三级主题：' + '、'.join(missing))
            for title in required:
                start = next(i for i, b in enumerate(data['blocks']) if b.get('type') == 'heading' and b.get('text') == title)
                end = next((i for i in range(start+1, len(data['blocks'])) if data['blocks'][i].get('type') == 'heading'), len(data['blocks']))
                if not any(b.get('type') in ('paragraph', 'table', 'list') and
                           (b.get('text') or b.get('rows') or b.get('items')) for b in data['blocks'][start+1:end]):
                    raise ValueError('三级主题只有标题，没有实质内容：' + title)
            # 引用完整性由合并后的定向修复及严格数值校验处理。
            # 单段漏挂claim不应触发全节重写，更不能阻止该段进入修复步骤。
        narrative = section.get('content_kind') == 'project_background'
        writing_mode = section.get('writing_mode') or (
            '本节写有依据的区域或工程事实，先陈述具体资料，再简要联系工程问题。'
            '不写外业组织、操作步骤、校审流程、交付物或拟核实工作计划。'
            if narrative else
            '说明输入资料、操作步骤、方法选择条件、复核方式和交付成果；需要比选时给实际表格。'
        )
        scope = (
            '\n【分节执行】此次只写：' + section['title'] + '\n'
            + str(section.get('point') or '')
            + ('\n本节须实际生成下列方法资产块，不得只列图名或拟交付清单：' + '、'.join(section['required_assets'])
               if section.get('required_assets') else '')
            + ('\n【本节完整业务资源表】必须逐项输出全部rows，按columns字段作为正式展示列，可另加任务适配列；'
               '不得简化为选摘，不增加单位、不按版面删项；不写“原表数量/原表用途”等内部核对字段名，'
               '来源标识用于claims，不叙述录入、采用、回放或核对过程。\n'
               + json.dumps(_display_resource_table(section['resource_table']), ensure_ascii=False) if section.get('resource_table') else '')
            + ('\n【本节必须交代的工程数量口径】将业务数值、算术差异和采用办法写入同一范围说明段；'
               '这是本次采用输入，不据此杜撰确认日期或官方澄清。\n'
               + json.dumps(section['numeric_bases'], ensure_ascii=False) if section.get('numeric_bases') else '')
            + '\n【已复核的方法卡】\n' + str(section.get('guide') or '')
            + ('\n【本节正文检查】不要输出下列编辑过程或免责短语，直接写事实和工作；必要技术条件改为具体确定路径，缺项仅进open_questions：'
               + json.dumps(section['forbidden_phrases'],ensure_ascii=False) if section.get('forbidden_phrases') else '')
            + ('\n【必须分别展开的三级主题】只把title字段逐字作为type=heading、level=3的text，不加编号；requirements是写作说明，不是标题。\n' + json.dumps([
                {'title': s['title'], 'requirements': s.get('point', '')} for s in section.get('subtopics', [])], ensure_ascii=False)
                if section.get('subtopics') else '')
            + '\n只输出当前小节，不重复其他小节；当前小节承担工程概况时按其范围展开。用二级标题及必要三级标题组织。'
            + writing_mode
            + f"当前节唯一二级标题为‘{section['title']}’，其他主题不要在本节重新成章。"
            '每个含具体数字的段落、列表或表格都要用自己的block_id建立claim和来源，不共用邻段的claim。'
            '统计指标注明统计年度；机构、网页及发布日期保留结构化引用与出处附注，不段段加来源前缀。发布时间不是统计年份。'
            '缺少人员或设备证据时列入 open_questions，不编造资源。'
            '只关联当前小节实际响应的要求，不把整章要求都声称已响应。'
            '提出的方法写为拟采取的工作安排，不冒充已完成成果。不要断言常规压实即可、疏浚料一定可填筑等未经勘察试验验证的条件。'
            '纯方法说明无需创建 claim；项目事实、合同义务必须有对应来源。禁止把 requirement_id 当作 source_id。'
            '不要为无来源的方法强行生成 paraphrase。不要重复全章的事实冲突说明，未引用冲突数值时无需提及。'
            '方法卡中的禁止性要求是内部生成约束，不要写进正文；正文不得出现模型、白名单、参考稿、历史稿、系统校验等内部编写用语。'
            '正文使用规范中文，除确有必要的专业缩写外，不混入无意义英文修饰。'
            f'篇幅按内容需要，约{section.get("target_length", "1000—1800")}字；不受整章统一字数限制。'
        )
        cache = directory / f'{index:03}.json' if directory else None
        progress('running', index, section['title'])
        try:
            if cache and cache.exists():
                saved = json.loads(cache.read_text(encoding='utf-8'))
                data, cost = saved['data'], saved['usage']
                validate_part(data)
                merge_sections([data])
                # 复用内容保留原响应，当前尝试没有新发生模型费用。
                cost = {**cost, 'input_tokens': 0, 'output_tokens': 0, 'retries': 0}
                progress('reused', index, section['title'])
            else:
                data, cost = call(client, system + scope, prompt + scope, validate_part,
                                  max_tokens=int(section.get('max_tokens', 10000)), purpose=f'section-{index}')
                merge_sections([data])
                if cache:
                    cache.write_text(json.dumps({'data': data, 'usage': cost}, ensure_ascii=False), encoding='utf-8')
                progress('completed', index, section['title'])
        except Exception as exc:
            if directory and getattr(exc, 'invalid_attempts', None):
                failures = directory / 'failures'
                failures.mkdir(exist_ok=True)
                stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
                (failures / f'{index:03}-{stamp}.json').write_text(json.dumps({
                    'section': section, 'error': str(exc),
                    'invalid_attempts': exc.invalid_attempts,
                }, ensure_ascii=False, indent=2), encoding='utf-8')
            progress('failed', index, section['title'])
            raise
        parts.append(data)
        for key in ('input_tokens', 'output_tokens', 'retries'):
            usage[key] += int(cost.get(key) or 0)
        usage['model'] = cost.get('model') or usage['model']
        usage['structure_normalizations'].extend({'section': index, **item}
            for item in data.get('_section_normalizations', []))
    progress('assembled', len(sections), '')
    return merge_sections(parts), usage
