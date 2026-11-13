"""Optional model evidence audit of nonnumeric site assertions; never approves facts."""
import json


def audit(client, blocks, facts, evidence, doc_titles, *, skill):
    from app.services import chapter_generation as cg
    from app.services import proposed_schedule
    by_id={b['id']:cg._block_search_text(b) for b in blocks}
    typed_plans = [b['id'] for b in blocks if proposed_schedule.validated(b, evidence)]
    def validate(data):
        if not isinstance(data,dict) or set(data)!={'findings'} or not isinstance(data['findings'],list) or len(data['findings'])>20:
            raise ValueError('Only a bounded findings array is allowed')
        for item in data['findings']:
            if not isinstance(item,dict) or set(item)!={'block_id','quote','reason'}:
                raise ValueError('Each finding requires block_id, quote and reason only')
            if item['block_id'] not in by_id or not isinstance(item['quote'],str) or len(item['quote'])<5:
                raise ValueError('Finding must identify an actual block and a substantive quotation')
            if item['quote'] not in by_id[item['block_id']]:
                raise ValueError('Finding quotation must occur verbatim in the reviewed block')
            if not isinstance(item['reason'],str) or not item['reason'].strip():
                raise ValueError('Finding requires a concrete evidence or technical reason')
    system=('你是水利勘察设计技术标的独立证据审阅员，只返回JSON：'
        '{"findings":[{"block_id":"真实块ID","quote":"正文逐字短引文","reason":"具体问题"}]}。'
        '这是尚未履约的投标方法方案，全文中的工作动作默认是未来安排，不要求每句重复拟或将。'
        '只检查把未经证明的本工程现场条件写成已知事实的陈述，'
        '尤其地层组合、地下水、流速水深、岸坡、建筑物密度、交通通视和已完成调查。'
        '其他合同、数据冲突和专业方法由专门流程复核，不在这里扩张审查范围。'
        '只报确切的现场事实证据缺口；拟开展的工作、投标人自身组织安排、条件性措施、'
        '一般技术原理不需要假造外部事实依据，不因资料未取得就否认正常履约任务。'
        '来源已有明确支持的不要报，不把“拟调查”误报为“已经调查”。'
        'typed_proposed_schedule_blocks中的相对日是经结构和总周期校验的投标拟安排，不是现场参数，不报成无依据现状。'
        '以下均是正确的未来任务，绝不报：'
        '“取得水位数据后分析补排关系”；“查明沿线地下水类型与埋深”；'
        '“控制点选择满足通视要求的点位，遇遮挡时调整”；'
        '“清单在踏勘后更新”；“结合经复核成果开展计算”；“临水作业执行安全交底”。'
        '“沿线建筑物可能遮挡视线”是风险假设，不是建筑物密集的现状结论。'
        '“部分河段水深流急”“粗细粒土沿程交替出现”才是需项目依据的现状断言。'
        '引用只截取该现状断言的最小原句，不引用方法安排来凑问题。'
        '来源明确一个分段含某项工程，可正常概括其归属，不要求来源与正文逐字相同。'
        '每条只引用有问题的原句，不改正文、不批准事实、不输出评分和通过结论。'
        '修正方向应是有实际依据的事实或具体调查验证任务，不能用免责句补空。'
        '\n当前规则：'+skill.get('generation_brief',''))
    payload={'body':[{'id':b['id'],'type':b['type'],'text':by_id[b['id']]} for b in blocks],
        'typed_proposed_schedule_blocks': typed_plans,
        'facts':[{'id':str(f.id),'key':f.key,'value':f.value,'quote':f.quote,
                  'conditions':getattr(f,'conditions',{}) or {}} for f in facts],
        'sources':[{'id':str(e.id),'title':doc_titles.get(str(e.id),''),'text':e.text} for e in evidence]}
    result,usage=cg._call_json(client,system,json.dumps(payload,ensure_ascii=False),validate,
        max_tokens=6000,purpose='generation-evidence-review')
    return result,usage
