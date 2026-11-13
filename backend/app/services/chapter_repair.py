"""由配置模型定向修复错引段落，仍经过原有来源及数值校验，失败则保留问题。"""
from copy import deepcopy
from copy import copy
import json,hashlib,logging
from pathlib import Path
from app.services import generation_runtime as runtime

logger=logging.getLogger(__name__)


def evidence_candidates(problems, evidence, doc_titles):
    """Give the model precise source locations; these are hints, not bindings."""
    from app.services import chapter_generation as cg
    hints = {}
    for bid, values in problems.items():
        wanted={cg._normalize_number(n)for n in values}
        candidates=[]
        for source in evidence:
            text=source.text or ''
            covered=wanted & {cg._normalize_number(n)for n in cg._numbers_in(text)}
            if not covered:continue
            excerpts=[]
            # Preserve raw quotations. Never manufacture a number or attach
            # its source automatically merely because another field is equal.
            for token in values:
                pos=text.find(str(token))
                if pos>=0:
                    excerpt=text[max(0,pos-160):pos+len(str(token))+200]
                    if excerpt not in excerpts:excerpts.append(excerpt)
            title=doc_titles.get(str(source.id),'')
            candidates.append({'evidence_id':str(source.id),'title':title,
                'matching_numbers':sorted(covered),'excerpts':excerpts[:5],
                'claim_type_hint':'historical_reference' if title.startswith('授权参考：') else 'regional_background'})
        candidates.sort(key=lambda item:(item['claim_type_hint']=='historical_reference',-len(item['matching_numbers'])))
        hints[bid]=candidates[:4]
    return hints


def repair_batches(ordered,blocks):
    """长资源表单独修订，避免和其他块一起耗尽输出预算而截断。"""
    by_id={b['id']:b for b in blocks};batch=[]
    for bid in ordered:
        large=by_id[bid].get('type')=='table' and len(by_id[bid].get('rows')or[])>20
        if large:
            if batch:yield batch;batch=[]
            yield [bid]
        else:
            batch.append(bid)
            if len(batch)==4:yield batch;batch=[]
    if batch:yield batch


def repair_overview(client, blocks, claims, facts, evidence, allowed, consistency, research, doc_titles,
                    issue_targets=None, review_context=None,checkpoint_dir=None,writing_context=None,
                    indicator_directives=None):
    from app.services import chapter_generation as cg
    probe = cg._sanitize_numbers(deepcopy(blocks), claims, facts, evidence, allowed, [], [],
                                  consistency_numbers_by_fact=consistency)
    targets = set(probe) | ({b['id'] for b in blocks} & set(issue_targets or []))
    sources = {str(s.id): s for s in evidence}
    # Publication dates belong to source metadata. They are not automatically
    # the statistical year, and must not force repetitive source-preface prose.
    if not targets:
        return {'attempted': False, 'applied': False}, {}
    if len(targets) > 40:
        return {'attempted': False, 'applied': False, 'reason': '超过40个问题块，需分节重新生成'}, {}
    selected = [b for b in blocks if b['id'] in targets]
    fact_ids = {str(f.id) for f in facts}
    checked = {}

    def validate(data):
        new_blocks = data.get('blocks') or []
        if {b.get('id') for b in new_blocks} != targets or len(new_blocks) != len(targets):
            raise ValueError('只能修改给定块，块ID必须完整且不能重复')
        if {b['id']: b.get('type') for b in new_blocks} != {b['id']: b.get('type') for b in selected}:
            raise ValueError('不得改变块类型或创建章节')
        from app.services import proposed_schedule
        before_blocks = {b['id']: b for b in selected}
        for block in new_blocks:
            original = before_blocks[block['id']]
            if proposed_schedule.validated(original, evidence):
                if (not proposed_schedule.validated(block, evidence)
                        or [row[1:3] for row in original['rows']] != [row[1:3] for row in block['rows']]):
                    raise ValueError('已校验的拟定进度表须保留相对日起止和完整阶段；引用或文风修复不能删除计划天数')
        if any('【待核实】' in cg._block_search_text(b) or '按招标文件载明米' in cg._block_search_text(b)
               or cg.REGEN_REQUIRED_TEXT in cg._block_search_text(b)
               or '第按招标文件载明段' in cg._block_search_text(b)
               for b in new_blocks):
            raise ValueError('不能用占位短语替换具体数据')
        local_issues = []
        cg._expand_public_aliases(data, research.public_alias, set(sources))
        normalized = cg._normalize_claims(data.get('claims', []), new_blocks, set(sources), fact_ids,
            local_issues, source_texts={k: cg._normalize_ws(s.text or '') for k, s in sources.items()},
            fact_texts={str(f.id): cg._normalize_ws(f.quote or f.value or '') for f in facts},
            fact_source_map={str(f.id): [str(x) for x in f.source_ids or []] for f in facts})
        invalid = [i for i in local_issues if not (i.get('status') == 'verified' and i.get('severity') == 'minor')]
        if invalid:
            raise ValueError('修复后的引用仍不合格：' + json.dumps(invalid[:3], ensure_ascii=False))
        if indicator_directives:
            from app.services import regional_indicators
            violations=regional_indicators.detect_card_violations(new_blocks,indicator_directives)
            if violations:
                raise ValueError('修复后仍未遵守已核定指标/统计期：'+json.dumps(violations[:3],ensure_ascii=False))
        remaining = cg._sanitize_numbers(deepcopy(new_blocks), normalized, facts, evidence, allowed, [], [],
                                 consistency_numbers_by_fact=consistency,proposed_plan_blocks=blocks)
        if remaining:
            detail={bid:{'numbers':values,'declared_sources':sorted({sid for claim in normalized
                        if claim['block_id']==bid for sid in claim.get('source_ids',[])})}
                    for bid,values in remaining.items()}
            raise ValueError('以下块的具体数值仍未被本块引用支持，请核对相同指标、单位和年份并选对来源；'
                             '已有真实数据应补正确关联，不靠删除整段过检：'+json.dumps(detail,ensure_ascii=False))
        if review_context:
            if review_context.get('require_correct_hydrology_interface'):
                from app.services.proposal_acceptance import method_findings
                if method_findings(new_blocks):
                    raise ValueError('修复后仍把地质资料作为确定洪峰/设计流量的直接依据，请按水文与水力分工重写接口')
            before = {b['id']: b for b in selected}
            for block in new_blocks:
                original = before[block['id']]
                if block.get('type') == 'table' and (
                    block.get('headers') != original.get('headers')
                    or len(block.get('rows') or []) != len(original.get('rows') or [])
                    or any(not isinstance(row, list) or len(row) != len(block.get('headers') or [])
                           for row in block.get('rows') or [])
                ):
                    raise ValueError(f"表格{block['id']}须保留表头{original.get('headers')}和{len(original.get('rows')or[])}行；"
                                     f"当前表头{block.get('headers')}、{len(block.get('rows')or[])}行。不得改表头或增删行，条件写在现有单元格内。")
                cell_guards = review_context.get('editable_table_cells') or {}
                if block.get('type') == 'table' and block['id'] in cell_guards:
                    editable = {tuple(cell) for cell in cell_guards[block['id']]}
                    for row_index, (old_row, new_row) in enumerate(zip(original['rows'], block['rows'])):
                        for col_index, (old_cell, new_cell) in enumerate(zip(old_row, new_row)):
                            if (row_index, col_index) not in editable and old_cell != new_cell:
                                raise ValueError(f"表格{block['id']}第{row_index+1}行第{col_index+1}列为受保护单元格，须逐字保留")
                for phrase in review_context.get('forbidden_by_block', {}).get(block['id'], []):
                    if phrase in cg._block_search_text(block):
                        raise ValueError('专业审读确认的问题仍存在：'+phrase)
        before_assets = {b['id']: b for b in selected if b.get('type') in ('equation', 'diagram')}
        for block in new_blocks:
            if block['id'] in before_assets:
                original = before_assets[block['id']]
                if any(block.get(k) != original.get(k) for k in ('asset_key','asset_hash','asset')):
                    raise ValueError('定向修复不得改写冻结公式或示意模板')
                if review_context and review_context.get('preserve_flow_structure') and any(
                    block.get(k) != original.get(k) for k in ('nodes','edges')):
                    raise ValueError('文风修复不得改变流程节点或连线，仅修正图题及适用说明')
                from app.services.method_assets import validate_frozen
                validate_frozen(block)
        checked.update(blocks=new_blocks, claims=normalized)

    payload = {'blocks': selected, 'numeric_problems': probe,
        'evidence_candidates':evidence_candidates(probe,evidence,doc_titles),
        'facts': [{'fact_id': str(f.id), 'key': f.key, 'value': f.value, 'unit': f.unit,
                   'quote': f.quote} for f in facts],
        'sources': [{'evidence_id': str(s.id), 'title': doc_titles.get(str(s.id)), 'text': s.text,
                     'claim_type_hint':('historical_reference' if doc_titles.get(str(s.id),'').startswith('授权参考：') else
                                        'regional_background' if doc_titles.get(str(s.id),'').startswith('公开检索：') else None)} for s in evidence],
        'source_metadata': [{key: item.get(key) for key in ('block_ids','org','title','stat_year','published_date')}
                            for item in research.sources],
        'derived_numbers': {fid: sorted(nums) for fid, nums in consistency.items()}}
    if indicator_directives:
        payload['indicator_directives'] = indicator_directives
    system = (
        '你是水利技术标校对员，只输出JSON对象，含blocks和claims。只修复指定原段落及引用，不重写全章。'
        '数据必须由该块实际引用的来源支撑，可以补入给定的正确来源，也可以删去无依据的数值及其语句。'
        '不得仅因为同一个数字在其他地方出现就给它错误的机构、对象、单位或年份。'
        '不要使用按招标文件载明、待核实等词替换缺失数字。不要为扩字数增添无关统计或管理流程。'
        '区域社会经济数据（政府统计公报、县情简介、政府工作报告中的GDP、财政、人口、收入、粮食、面积等）'
        '使用claim_type=regional_background并填source_ids，不得误标为project_fact；'
        'project_fact只用于本项目合同、规模、工期、招标范围等工程事实且必须填fact_refs。'
        '人口区划和土地等变化指标使用旧资料时标明原有资料年代，不能冒充现时指标；'
        '机构和网页发布日期留在引用元数据，正文不反复加来源前缀。'
        '气候资料发布年不是气象观测统计期，不把发布日期当统计期，也不补缺资料的免责声明。'
        '水文和资源若来自授权参考稿，不能假称出自仅记载地形的地方志网页。'
        '保留原块id和type。纯拟采取的检查、组织和工作方法不需要claim，此时claims可为空数组；'
        '不要把未来工作安排标成project_fact或normative_requirement，也不要因出现服务期限字样强造引文。'
        '有依据的既有事实才创建claim。作者概括优先用quote_scope=block、quote_type=paraphrase并关联实际来源，'
        '只选block_id，不重抄quote；程序从该块原文取得整块作者概括，绝不当直接摘录。'
        '例：{"id":"c1","block_id":"b1","quote_scope":"block","quote_type":"paraphrase",'
        '"claim_type":"normative_requirement","source_ids":["实际来源UUID"],"fact_refs":[]}。'
        'source_ids只填sources中的evidence_id，fact_refs只填facts中的fact_id。不能把二者混用。'
        '可用claim_type：regional_background(公开背景)、historical_reference(授权参考资料)、'
        'project_fact(本项目规模等，须有fact_refs)、normative_requirement等。source_ids只用给定块UUID。'
        '每个含数字的块都要有对应引用；各claim用id、block_id、quote、quote_type、claim_type、source_ids、fact_refs字段。'
        'evidence_candidates列出疑似支持缺失数字的原文位置，只是查找提示；须核对同一对象、指标、单位和年份再引用。'
        '公开数据优先使用政府相应年度原文，必要时改为原文单位；不能只凭数字相同绑定证据。'
        '政策名称可在句中保留正常引号，不把整句概括外包引号冒充直接摘录。'
        '有明确收入、人口和经济数据的来源时修正关联并保留信息，不靠删光有据指标来通过。'
    )
    if indicator_directives:
        system += (
            '\n【区域背景指标定向指令】同指标同对象只用indicator_directives给定的值：'
            'status=selected的组只写selected值；status=by_year的组，当前叙述只写最新年度值（可不标年），'
            '引用旧值必须在数值前标明原年；status=pending的组不得写入该指标，改列open_questions。'
            '同一指标同一对象不得并列同年冲突值；不同对象（如不同河流）的值不得合并为县域总量。'
        )
    if writing_context:
        system += ('\n【与首次生成一致的前置专业包与文风】\n'+str(writing_context)
                   +'\n优先只修正引用关联，有依据的正文保持原样；确需修改时仅修指定问题，'
                   '不新增取数过程、资料边界或采用过程说明，不把直接叙述改成免责语句。')
    if review_context:
        payload['professional_review'] = review_context
        system += ('按professional_review中已独立确认的问题及专业方法卡修复，保留原有正确工作内容。'
                   '缺输入不等于事实不存在，不写无依据的缺资质或未取得状态；改为资料核验与取得路径。'
                   '不得通过缩减采购义务、增加免责或删除比较方案换通过，其他未指定块不得修改。'
                   'table_shapes列明各表必须逐字保留的headers及row_count；不得改表头或增删行，条件和角色修订写在原有单元格中。')
        if review_context.get('editable_table_cells'):
            system += 'editable_table_cells使用从0开始的[行,列]坐标；对应表只能改这些单元格，其他单元格逐字保留。'
    ordered = [b['id'] for b in blocks if b['id'] in targets]
    applied, errors = [], []
    split_batches = []
    total_usage = {'input_tokens': 0, 'output_tokens': 0, 'retries': 0,'cached_batches':0}
    model_runs = []
    # 小批校对，单批失败不会让已正确修复的其他段落失效。
    pending = list(repair_batches(ordered,blocks))
    repair_client = copy(client)
    repair_client.single_validation_attempt = True
    repair_client.timeout = min(getattr(client, 'timeout', 180) or 180, 180)
    repair_client.total_request_timeout = 180
    while pending:
        batch = pending.pop(0)
        targets = set(batch)
        selected = [b for b in blocks if b['id'] in targets]
        checked = {}
        payload['blocks'] = selected
        payload['original_claims'] = [c for c in claims if c['block_id'] in targets]
        payload['numeric_problems'] = {k: v for k, v in probe.items() if k in targets}
        payload['evidence_candidates'] = evidence_candidates(payload['numeric_problems'], evidence, doc_titles)
        payload['table_shapes']=[{'id':b['id'],'headers':b['headers'],'row_count':len(b.get('rows')or[])}for b in selected if b.get('type')=='table']
        checkpoint=None
        if checkpoint_dir is not None:
            digest=hashlib.sha256(json.dumps({'system':system,'payload':payload,'model':getattr(client,'model',None)},
                ensure_ascii=False,sort_keys=True,default=str).encode('utf-8')).hexdigest()
            checkpoint=Path(checkpoint_dir)/(digest+'.json')
        logger.info('修订批次开始：%s',','.join(batch))
        try:
            if checkpoint is not None and checkpoint.exists():
                cached=json.loads(checkpoint.read_text('utf-8'))
                value=cached['result']
                fingerprint=hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode('utf-8')).hexdigest()
                if cached.get('request_sha256')!=digest or cached.get('result_sha256')!=fingerprint:
                    raise ValueError('修订断点被修改，拒绝复用')
                validate(value);usage=cached['usage'];total_usage['cached_batches']+=1
            else:
                if not runtime.claim_repair(batch):
                    errors.append({'block_ids': batch, 'error': '自动修复已到本章时限或重复次数上限，保留待审校问题。',
                                   'code': 'REPAIR_DEFERRED'})
                    continue
                runtime.progress('evidence_repair', block_ids=batch, remaining_batches=len(pending),
                                 repair_kind='professional' if review_context else 'evidence')
                value, usage = cg._call_json(repair_client, system, json.dumps(payload, ensure_ascii=False, default=str),
                                        validate, max_tokens=11000 if any(len(b.get('rows')or[])>20 for b in selected) else 6500,
                                        purpose='professional-review-repair' if review_context else 'overview-evidence-repair')
                if checkpoint is not None:
                    # 仅保存经过本次完整引用/数值/表格/资产校验的结果；恢复时仍重新校验。
                    checkpoint.parent.mkdir(parents=True,exist_ok=True)
                    record={'schema':'chapter-repair-checkpoint/v1','request_sha256':digest,
                        'result_sha256':hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode('utf-8')).hexdigest(),
                        'result':value,'usage':usage}
                    temp=checkpoint.with_suffix('.tmp');temp.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(checkpoint)
        except cg.LLMError as exc:
            if len(batch) > 1 and exc.code == 'LLM_OUTPUT_INVALID':
                split_batches.append({'block_ids':list(batch),'error':str(exc),'failed_attempt_usage':'unknown'})
                pending[:0] = [[bid] for bid in batch]
                logger.warning('批次校验失败，拆成单块修复：%s',','.join(batch))
                continue
            errors.append({'block_ids': sorted(targets), 'error': str(exc)})
            logger.warning('修订批次未通过：%s',','.join(batch))
            continue
        mapping = {b['id']: b for b in checked['blocks']}
        blocks[:] = [mapping.get(b['id'], b) for b in blocks]
        claims[:] = [c for c in claims if c['block_id'] not in targets] + checked['claims']
        applied.extend(targets)
        logger.info('修订批次通过：%s',','.join(batch))
        for key in total_usage:
            total_usage[key] += int(usage.get(key) or 0)
        model_runs.append({'requested_model': usage.get('requested_model') or getattr(client, 'model', ''),
                           'model': usage.get('model', '')})
    total_usage['model_runs'] = model_runs
    total_usage['requested_model'] = getattr(client, 'model', '')
    total_usage['model'] = next((r['model'] for r in reversed(model_runs) if r['model']), '')
    return {'attempted': True, 'applied': bool(applied), 'block_ids': sorted(applied),
            'errors': errors, 'split_batches':split_batches,
            'remaining_block_ids': [bid for bid in ordered if bid not in applied]}, total_usage
