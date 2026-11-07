"""DeepSeek-only correction of two optional source links, preserving all business text."""
from copy import deepcopy
from pathlib import Path
from uuid import UUID
import json
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import ChapterRevision, Chapter, Project, FactRevision, User
from app.llm import AnthropicCompatClient
from app.services import chapter_generation as cg, audit
from app.services.professional_repair import review_evidence

assert settings.database_url.split('?')[0].endswith('/bid_poc')
out = Path('var/quality/s2-implementation-2026-10-29/d52-review/claim-semantic-review')
out.mkdir(exist_ok=False)
save = lambda p, d: p.write_text(json.dumps(d, ensure_ascii=False, indent=2, default=str), 'utf-8')
targets = {'s1b2', 's7b3'}
with SessionLocal() as db:
    base = db.get(ChapterRevision, UUID('ad99df58-4014-4dd0-a7a9-a40e57d8c0cc'))
    latest = db.query(ChapterRevision).filter_by(chapter_id=base.chapter_id).order_by(ChapterRevision.revision.desc()).first()
    assert latest.id == base.id
    chapter = db.get(Chapter, base.chapter_id); project = db.get(Project, chapter.project_id)
    snapshot = deepcopy(base.input_snapshot)
    facts = db.query(FactRevision).filter(FactRevision.id.in_([UUID(x) for x in snapshot['fact_revision_ids']])).all()
    sources, _ = review_evidence(db, project.id, snapshot['source_block_ids'], [], snapshot['as_of'])
    original = deepcopy(base.content_json)
    claims = [c for c in original['claims'] if c.get('block_id') in targets]
    sid = '6f8f4b69-4efe-4897-9ab8-4f43119e60ed'
    source = next(s for s in sources if str(s.id) == sid)
    system = ('你是技术标引用语义复核员，只输出JSON对象{"claims":[]}，不生成或修改正文。'
        '本次仅复核给定两个块的claims。人员表只能证明历史岗位/人员属性，不能证明设计与勘察的上下级、兼任管理职责已由该表规定。'
        '拟定的组织关系和管理职能属于proposed_method；纯工作安排无需创建claim，可以返回空claims。'
        '删除无实质依据的可选引用关联，不为保留引用编造原文含义或补引其他文件。'
        '如保留任何claim，block_id仅限给定两个块，来源和事实ID仅用白名单，引用类型准确。正文、人数、其他块和其他引用不在修改范围。')
    payload = {'blocks': [b for b in original['blocks'] if b['id'] in targets], 'claims': claims,
        'source': {'id': sid, 'text': source.text},
        'available_fact_ids': [str(f.id) for f in facts], 'source_ids': [str(s.id) for s in sources],
        'finding': '两条引用把人员表借作拟定管理分支和兼任安排的依据；附录将其显示为来源的作者概括，超出源表所载含义。'}
    def validate(data):
        if set(data) != {'claims'} or not isinstance(data['claims'], list): raise ValueError('Only claims may change')
        if any(c.get('block_id') not in targets for c in data['claims']): raise ValueError('Claim target outside selection')
        issues = []
        normalized = cg._normalize_claims(deepcopy(data['claims']), original['blocks'], {str(s.id) for s in sources}, {str(f.id) for f in facts}, issues,
            source_texts={str(s.id): cg._normalize_ws(s.text or '') for s in sources},
            fact_texts={str(f.id): cg._normalize_ws(f.quote or f.value or '') for f in facts},
            fact_source_map={str(f.id): [str(x) for x in f.source_ids or []] for f in facts})
        if issues: raise ValueError('Claims still invalid')
        if any(sid in c.get('source_ids', []) for c in normalized): raise ValueError('Roster cannot prove proposed reporting/management relationships')
    client = AnthropicCompatClient(); assert client.model == 'deepseek-v4.1-flash'
    save(out / 'input.json', {'system': system, 'payload': payload})
    result, usage = cg._call_json(client, system, json.dumps(payload, ensure_ascii=False), validate, max_tokens=2500, purpose='claims-only-semantic-review')
    save(out / 'model-output.json', result)
    content = deepcopy(original)
    content['claims'] = [c for c in content['claims'] if c.get('block_id') not in targets] + result['claims']
    assert content['claims'] != original['claims']
    assert content['blocks'] == original['blocks'] and content['requirement_responses'] == original['requirement_responses']
    assert [c for c in content['claims'] if c.get('block_id') not in targets] == [c for c in original['claims'] if c.get('block_id') not in targets]
    metadata = {'reviewer': 'GPT', 'business_model': client.model, 'base_revision_id': str(base.id), 'target_blocks': sorted(targets),
        'finding': payload['finding'], 'body_unchanged': True, 'untargeted_claims_unchanged': True,
        'open_questions_unchanged': True, 'whole_project_approved': False, 'user_approval': False, 'usage': usage}
    snapshot.setdefault('claim_semantic_review_history', []).append(metadata)
    user = db.query(User).filter_by(account='alice').one()
    revision = ChapterRevision(tenant_id=base.tenant_id, chapter_id=base.chapter_id, revision=base.revision+1, base_revision=base.revision,
        content_json=content, input_snapshot=snapshot, model=client.model, prompt_version='claims-only-semantic-review-v1',
        status=base.status, source_state=base.source_state, issues=deepcopy(base.issues), open_questions=deepcopy(base.open_questions),
        sub_outline=deepcopy(base.sub_outline), created_by=user.id, input_tokens=usage['input_tokens'], output_tokens=usage['output_tokens'])
    db.add(revision); db.flush()
    audit.record(db, user, 'chapter.claim_semantic_review', 'chapter', base.chapter_id, metadata)
    save(out / 'result.json', {'revision': cg.serialize_revision(revision), 'review': metadata})
    save(out / 'final-selection.json', {str(revision.chapter_id): str(revision.id)})
    db.commit()
    print('CLAIMS_REVIEWED', revision.id, revision.revision, flush=True)
