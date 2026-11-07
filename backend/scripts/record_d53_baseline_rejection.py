"""Record human rejection of the unchanged generic safety draft, after generation stops."""
from copy import deepcopy
from pathlib import Path
from uuid import UUID
import hashlib
import json
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import ChapterRevision, User
from app.services import audit, chapter_generation as cg

assert settings.database_url.split('?')[0].endswith('/bid_poc')
out = Path('var/quality/s2-implementation-2026-10-29/d53-review/baseline-independent-review')
assert not out.exists()
findings = {
    'b2': '现稿将坑探作为确定作业；对应claims引用的招标范围/规模未证明已采用坑探，须回到实际勘察任务与条件选择。',
    'b12': '所引分包条款明确质量连带责任，联合体条款是另一对象，不能据此直接证明分包安全连带责任。',
    'b18': '钻探防护手套未区分回转设备运行状态，须处理缠绕危险和停机断能检修，不能作为所有钻探工序统一要求。',
    'b22': '把岸坡坑探开挖和水上钻探平台作为既定施工方法，缺少实际任务依据，专业安全措施亦不充分。',
    'b23': '救援缺少救援人员防护、禁止盲目入水入井、报警并行及停止后恢复核验，不能只写先救人。',
    'b27': '未明确的穿堤建筑物等不应作为已确定对象扩展，先核实际工程和保护接口。',
    'b34': '收尾重点在施工方主体责任，须正面落实外业、设计成果与现场技术服务责任，补室内消防用电等实质措施。',
}
with SessionLocal() as db:
    base = db.get(ChapterRevision, UUID('559703c7-776d-45e3-a127-15279c704b8e'))
    head = db.query(ChapterRevision).filter_by(chapter_id=base.chapter_id).order_by(ChapterRevision.revision.desc()).first()
    assert head.id == base.id, 'Generation completed or chapter changed; review the new head instead'
    content = deepcopy(base.content_json)
    issues = deepcopy(base.issues or [])
    ids = {b['id'] for b in content['blocks']}
    assert set(findings) <= ids
    for bid, reason in findings.items():
        issues.append({'code': 'PROFESSIONAL_REVIEW', 'severity': 'blocker', 'status': 'found',
            'block_id': bid, 'message': reason, 'summary': reason,
            'detail': {'reviewer': 'GPT', 'basis_revision_id': str(base.id), 'body_changed': False},
            'review_basis_revision_id': str(base.id), 'review_basis_stale': False})
    user = db.query(User).filter_by(account='alice').one()
    snapshot = deepcopy(base.input_snapshot)
    metadata = {'reviewer': 'GPT', 'business_body_changed': False, 'accepted': False, 'findings': findings,
        'base_revision_id': str(base.id), 'body_sha256': hashlib.sha256(json.dumps(content['blocks'], ensure_ascii=False, sort_keys=True).encode()).hexdigest()}
    snapshot['independent_rejection_review'] = metadata
    revision = ChapterRevision(tenant_id=base.tenant_id, chapter_id=base.chapter_id, revision=base.revision+1,
        base_revision=base.revision, content_json=content, input_snapshot=snapshot, model=base.model,
        prompt_version='independent-rejection-record-v1', status=base.status, source_state=base.source_state,
        issues=issues, open_questions=deepcopy(base.open_questions), sub_outline=deepcopy(base.sub_outline),
        created_by=user.id, input_tokens=0, output_tokens=0)
    db.add(revision); db.flush()
    assert revision.content_json == base.content_json and revision.open_questions == base.open_questions
    audit.record(db, user, 'chapter.independent_professional_rejection', 'chapter', base.chapter_id, metadata)
    out.mkdir()
    (out / 'decision.json').write_text(json.dumps({**metadata, 'revision_id': str(revision.id), 'revision': revision.revision}, ensure_ascii=False, indent=2), 'utf-8')
    (out / 'result.json').write_text(json.dumps({'revision': cg.serialize_revision(revision)}, ensure_ascii=False, indent=2, default=str), 'utf-8')
    db.commit()
    print('REJECTED_UNCHANGED_BODY', revision.id, revision.revision, 'blockers', len(findings))
