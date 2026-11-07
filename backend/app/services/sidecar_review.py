"""按完整正文复核问题与要求响应；只更新审阅记录，不批准事实或改写正文。"""
from copy import deepcopy
import hashlib,json
import re
from pathlib import Path
from uuid import UUID
from app.models import ChapterRevision,Chapter,Project,FactRevision,RequirementRevision
from app.llm import AnthropicCompatClient
from app.services import chapter_generation as cg,audit
from app.services.access import require_project_access

PHASES={'投标前核验','设计资料核验','合同任务核验'}


def normalize_optional_input_refs(data,known_inputs):
    """只撤去跨资源类别的可选摘要，不补事实、不删除问题、不批准条件。"""
    allowed={x['id']for x in known_inputs};notes=[]
    for item in data.get('question_reviews')or[]:
        ids=item.get('known_input_ids')or[]
        if isinstance(ids,list)and set(ids)<=allowed and re.search(r'施工机械|施工阶段.*设备|建设施工.*设备',item.get('question')or''):
            removed=[x for x in ids if x.startswith('equipment:')]
            if removed:
                item['known_input_ids']=[x for x in ids if x not in removed]
                notes.append({'index':item.get('index'),'removed':removed,'reason':'勘察设计设备摘要不作建设施工机械依据'})
    return notes


def validate_review(data,questions,requirements,blocks,known_inputs):
    if set(data)-{'question_reviews','requirement_responses'}:raise ValueError('审阅不能包含审批或正文修改')
    reviews=data.get('question_reviews')or[]
    indexes=[x.get('index')for x in reviews]
    if len(reviews)!=len(questions)or any(type(x)is not int for x in indexes)or set(indexes)!=set(range(len(questions))):
        raise ValueError('必须逐项复核全部问题，不能增删或重复')
    allowed_inputs={x['id']for x in known_inputs}
    for item in reviews:
        if not isinstance(item.get('question'),str)or not item['question'].strip()or item.get('phase')not in PHASES:
            raise ValueError('问题文本和核验阶段必填')
        if set(item)-{'index','question','phase','known_input_ids'}:
            raise ValueError('审阅不能输出审批、已确认、已解决等额外状态')
        ids=item.get('known_input_ids')or[]
        if not isinstance(ids,list)or not set(ids)<=allowed_inputs:
            raise ValueError(f"问题{item['index']}只能选择已核验输入摘要ID，不能自行写已知结论")
        if any(x.startswith('equipment:')for x in ids)and re.search(r'施工机械|施工阶段.*设备|建设施工.*设备',item['question']):
            raise ValueError('勘察设计投入设备不能作为建设施工机械已有配置的依据')
    responses=data.get('requirement_responses')or[]
    expected={str(x.id)for x in requirements};received=[str(x.get('requirement_id'))for x in responses]
    if len(received)!=len(expected)or set(received)!=expected:raise ValueError('要求响应须与冻结的全部要求一一对应')
    ids={b['id']for b in blocks}
    for response in responses:
        if set(response)-{'requirement_id','block_ids','coverage','note'}:raise ValueError('要求响应不得包含审批或事实确认状态')
        refs=response.get('block_ids')or[]
        if response.get('coverage')not in cg.COVERAGE_VALUES or not set(refs)<=ids:
            raise ValueError('覆盖结论或正文块引用不正确')
        if response['coverage']in ('addressed','partial')and not refs:raise ValueError('声明响应须指向实际正文')
        if not isinstance(response.get('note'),str)or not response['note'].strip():raise ValueError('应说明覆盖内容和缺口')


def review(db,user,base_id,*,question_findings=None,requirement_findings=None,artifact_dir=None):
    from app.services.professional_repair import review_evidence
    from app.services.resource_context import adopted_equipment_table
    from app.services.design_basis import usable_metadata
    base=db.get(ChapterRevision,UUID(str(base_id)))
    if base is None:raise ValueError('Base revision unavailable')
    chapter=db.get(Chapter,base.chapter_id);project=db.get(Project,chapter.project_id)
    require_project_access(db,user,project.id,min_role='writer')
    if base.tenant_id!=user.tenant_id or chapter.archived or base.needs_recheck:raise ValueError('Base revision unavailable')
    latest=db.query(ChapterRevision).filter_by(chapter_id=chapter.id).order_by(ChapterRevision.revision.desc()).first()
    if latest.id!=base.id:raise ValueError('Chapter changed after reviewed baseline')
    snapshot=deepcopy(base.input_snapshot);as_of=snapshot.get('as_of')
    evidence,_=review_evidence(db,project.id,snapshot['source_block_ids'],[],as_of)
    def records(model,key):
        wanted=snapshot[key]
        values=db.query(model).filter(model.id.in_([UUID(x)for x in wanted]),model.project_id==project.id).all()
        values,excluded=cg._filter_sourced_records(db,project.id,values,as_of)
        if excluded or len(values)!=len(wanted):raise ValueError('Frozen input unavailable')
        return values
    facts=records(FactRevision,'fact_revision_ids');requirements=records(RequirementRevision,'requirement_revision_ids')
    known_inputs=[]
    resource=adopted_equipment_table(db,project,facts,evidence,as_of=as_of)
    if resource:
        known_inputs.append({'id':'equipment:'+resource['source_id'],
            'summary':f"输入已载{len(resource['rows'])}项设备清单及名称、型号规格、数量、用途；不证明性能、检校或当期可调配状态。",
            'source_ids':[resource['source_id']],'fact_id':resource['adoption_fact_id'],'sha256':resource['content_sha256']})
    for source in evidence:
        if usable_metadata(source.text,as_of)and hashlib.sha256(source.text.encode('utf-8')).hexdigest()==source.content_sha256:
            values=json.loads(source.text)['standards']
            known_inputs.append({'id':'standards:'+str(source.id),'source_ids':[str(source.id)],'sha256':source.content_sha256,
                'summary':f"输入已核{len(values)}项适用时点标准的名称、编号及实施期："+'、'.join(x['code']for x in values)+'；仅明确标注的有限摘录可证明对应内容，不证明全部条款、公式及系数。'})
    content=deepcopy(base.content_json);blocks=content.get('blocks')or[];all_questions=deepcopy(base.open_questions or [])
    selected=sorted(question_findings)if question_findings is not None else list(range(len(all_questions)))
    if any(type(i)is not int or not 0<=i<len(all_questions)for i in selected):raise ValueError('Unknown question target')
    questions=[all_questions[i]for i in selected]
    if requirement_findings is not None:
        if not set(requirement_findings)<={str(r.id)for r in requirements}:raise ValueError('Unknown requirement target')
        requirements=[r for r in requirements if str(r.id)in requirement_findings]
    client=AnthropicCompatClient()
    if client.model!='deepseek-v4.1-flash':raise ValueError('Review must use configured DeepSeek')
    system=('你是水利技术标审阅员，只输出JSON，复核全章后的待确认事项和要求响应，不生成或改写正文。'
      '输出question_reviews和requirement_responses。question_reviews每项只含index、question、phase、known_input_ids。'
      'index对应输入原问题位置；全部保留，不合并删除，不判批准/确认/关闭；修正问题中的错误前提。'
      'phase只能为投标前核验、设计资料核验、合同任务核验。人员资格、授权投入等真实证明不能因正文已承诺而确认。'
      '输入未载明不等于现实未取得，使用核查/是否已取得等中性提问。已有型号数量不再一概说未提供，'
      '与性能、计量状态、调度投入、人员资格等未证明维度分开。正常设计提资不以合同是否单列作为责任前提。'
      'known_input_ids只能选择known_inputs中与该问题直接相关的完整ID，可为空数组；已知信息由服务端使用已核验摘要展示，'
      '不要自行输出known_information或basis字段，不编造已知结论，不能把正文拟承诺当履约证据。'
      'requirement_responses对全部冻结要求各一项，含requirement_id、block_ids(实际正文ID)、coverage(addressed/partial/unaddressed)、note。'
      '按完整章判断方法响应，说明实际覆盖和缺口，不拼接旧分节备注；有方法不证明设计结果/人员资格已经成立。'
      '输出仅为待复核审阅意见，禁止输出任何事实批准或问题已解决状态。')
    payload={'questions':[{'index':i,**{key:q[key]for key in ('question','category','severity','block_id')if key in q}}for i,q in enumerate(questions)],
        'body':[{'id':b['id'],'type':b['type'],'text':cg._block_search_text(b)}for b in blocks],
        'facts':[{'id':str(f.id),'key':f.key,'value':f.value,'quote':f.quote}for f in facts],
        'known_inputs':known_inputs,
        'requirements':[{'id':str(r.id),'quote':r.quote,'category':r.category}for r in requirements],
        'review_findings':{'questions':{i:question_findings[index]for i,index in enumerate(selected)}if question_findings is not None else {},
                          'requirements':requirement_findings or {}}}
    system+='严格修正review_findings中人工独立审读指出的问题，不以未来勘察设计尚未完成为由否认投标方法方案的响应；coverage不代表已获评分或已批准事实。'
    normalization_notes=[];attempts=[]
    def validate(data):
        raw=deepcopy(data)
        notes=normalize_optional_input_refs(data,known_inputs)
        try:validate_review(data,questions,requirements,blocks,known_inputs)
        except ValueError as exc:
            attempts.append(str(exc))
            if artifact_dir is not None:
                target=Path(artifact_dir);target.mkdir(parents=True,exist_ok=True)
                (target/f'rejected-review-{len(attempts)}.json').write_text(json.dumps({'error':str(exc),'unaccepted_model_output':raw},ensure_ascii=False,indent=2),encoding='utf-8')
            raise
        normalization_notes[:]=notes
    data,usage=cg._call_json(client,system,json.dumps(payload,ensure_ascii=False),validate,max_tokens=14000,purpose='whole-chapter-sidecar-review')
    pool={x['id']:x for x in known_inputs}
    for item in data['question_reviews']:
        q=all_questions[selected[item['index']]]
        provided=[pool[x]for x in item.get('known_input_ids')or[]]
        q.update(question=item['question'],phase=item['phase'],known_information='；'.join(x['summary']for x in provided),
            review_evidence=provided,review_basis_stale=False,review_basis_revision_id=str(base.id),
            review_status='reviewed_pending_verification')
    if requirement_findings is None:content['requirement_responses']=data['requirement_responses']
    else:
        changes={r['requirement_id']:r for r in data['requirement_responses']}
        content['requirement_responses']=[changes.get(r['requirement_id'],r)for r in content.get('requirement_responses')or[]]
    assert content.get('blocks')==base.content_json.get('blocks')and content.get('claims')==base.content_json.get('claims')
    metadata={'base_revision_id':str(base.id),'business_body_changed':False,'question_count':len(questions),
        'requirement_count':len(requirements),'automatic_confirmations':0,'usage':usage,'verified_input_summaries':known_inputs,
        'reviewed_question_indices':selected,'question_findings':question_findings,'requirement_findings':requirement_findings,
        'discarded_optional_references':normalization_notes,
        'body_sha256':hashlib.sha256(json.dumps(blocks,ensure_ascii=False,sort_keys=True).encode()).hexdigest()}
    snapshot.setdefault('sidecar_review_history',[]).append(metadata)
    rev=ChapterRevision(tenant_id=base.tenant_id,chapter_id=chapter.id,revision=base.revision+1,base_revision=base.revision,
        content_json=content,input_snapshot=snapshot,model=client.model,prompt_version='whole-chapter-sidecar-review-v1',
        status=base.status,source_state=base.source_state,issues=deepcopy(base.issues),open_questions=all_questions,
        sub_outline=deepcopy(base.sub_outline),created_by=user.id,input_tokens=usage.get('input_tokens',0),output_tokens=usage.get('output_tokens',0))
    db.add(rev);db.flush();audit.record(db,user,'chapter.review_sidecars','chapter',chapter.id,metadata)
    return rev
