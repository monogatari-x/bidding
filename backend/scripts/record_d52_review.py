"""Record concrete GPT review decisions; preserve text, claims and pending resource checks."""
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
from app.services import audit, chapter_generation as cg, issue_state, skills

assert settings.database_url.split('?')[0].endswith('/bid_poc')
root = Path('var/quality/s2-implementation-2026-10-29/d52-review')
run = root / 'professionally-repaired-20261105T101240'
out = run / 'independent-review'; out.mkdir(exist_ok=False)
read = lambda p: json.loads(p.read_text('utf-8'))
save = lambda p, d: p.write_text(json.dumps(d, ensure_ascii=False, indent=2, default=str), 'utf-8')
inspection = read(run / 'inspection.json')
checks = inspection['checks']
assert not any(v for k, v in checks.items() if k != 'active_blockers')
assert all(i['code'] == 'PROFESSIONAL_REVIEW' for i in checks['active_blockers'])
diff = read(run / 'target-diff.json')
assert len(diff) == 7 and all(r['changed'] for r in diff)
targets = {r['id'] for r in diff}
selected = read(run / 'sidecar-review/result.json')
expected_hash = inspection['body_sha256']
body_hash = lambda blocks: hashlib.sha256(json.dumps(blocks, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
lint_decisions = {
    ('SENTENCE_ANOMALY', 's1b2'): '重复片段是设计和勘察两个专业分支各自组成的正常句式，含明确责任与对象，全文审读未发现病句。',
    ('STYLE_LIST_DUMP', 's2b16'): '该段写核验基准、组织测量、保留记录、独立检查和交付数据，均有动作及对象，属于测量岗位实质职责。',
    ('STYLE_LIST_DUMP', 's5b4'): '逐级校审的角色和动作是必要的职责分工，独立校核、审核审定与项目负责人最终签发已在当前定修中区分。',
    ('STYLE_LIST_DUMP', 's7b5'): '岗位授权、载体台账、审批传输及交接回收均有具体执行主体和记录动作，保留必要保密流程。',
}
with SessionLocal() as db:
    base = db.get(ChapterRevision, UUID(selected['revision']['id']))
    head = db.query(ChapterRevision).filter_by(chapter_id=base.chapter_id).order_by(ChapterRevision.revision.desc()).first()
    assert head.id == base.id and not base.needs_recheck
    assert body_hash(base.content_json['blocks']) == expected_hash
    content = deepcopy(base.content_json); issues = deepcopy(base.issues or [])
    decisions = []
    for issue in issues:
        code = issue.get('code'); bid = issue.get('block_id'); reason = None
        if issue.get('status') == 'verified': continue
        if code == 'PROFESSIONAL_REVIEW':
            assert bid in targets
            reason = '已按具体审读要求核对定修差异和当前正文，7个目标均实际改变，原组织表及非目标块未变，职责/层级/权限及文风问题已解决。'
        elif issue.get('review_basis_stale') and bid in targets and (
                code in ('SENTENCE_ANOMALY', 'CLAIM_VERBATIM_DOWNGRADED') or str(code).startswith('STYLE_')):
            reason = '旧提示针对已被替换的文本，当前块已独立重读并通过新鲜数值、引用、范围、结构及短语检查；保留旧修订与原提示依据。'
        elif code == 'CLAIM_VERBATIM_DOWNGRADED':
            assert any(c['block_id'] == bid for c in content.get('claims', []))
            reason = '当前引文已保存为有来源的作者概括或合格直引，新鲜引用与数值验证通过，不把概括冒充逐字引文。'
        elif code == 'CLAIM_ID_DUPLICATED':
            ids = [c['id'] for c in content.get('claims', [])]
            assert len(ids) == len(set(ids))
            reason = '已逐项核对当前claim ID唯一且引用指向有效，旧重复记录保留，实际生效列表没有覆盖丢失。'
        elif code == 'SKILL_NUMERIC_TERM_UNSUPPORTED' and bid == 's1b5':
            skill = skills.load_skill(root=root.parent / 'candidate-1.5.56')
            fresh = skills.review_generated_content(skill, content['blocks'], content.get('claims', []))
            assert not any(i['code'] == code and i.get('block_id') == bid for i in fresh)
            reason = '原提示仅由表1的内部编号触发，组织表没有无据工程数值；共享编号判定已修正，真实数量/单位/比例尺反例仍拦截，当前规则重跑不再误报。'
        else:
            reason = lint_decisions.get((code, bid))
        if reason:
            prior = {k: issue.get(k) for k in ('status', 'summary', 'review_basis_stale', 'review_basis_revision_id')}
            issue.setdefault('detail', {})['prior_independent_review_basis'] = prior
            issue['review_basis_stale'] = False
            issue['review_basis_revision_id'] = str(base.id)
            issue['summary'] = '已独立复核：' + reason
            issue_state.transition(issue, 'verified', note=reason)
            decisions.append({'code': code, 'block_id': bid, 'reason': reason})
    assert not any(i.get('severity') in ('major', 'blocker') and i.get('status') != 'verified' for i in issues)
    coverage_changes = []
    notes = {
        'db1d4f7e-1fbd-49ff-84d3-ac1283d8216c': '本章机构图、岗位职责和工作机制已有具体方法响应；评分条款还包括人员配备齐全，实际资格、投入及相应附件尚未由本章证明，按该整条评分要求记部分覆盖，不据此宣称取得评分。',
        'f6fd87bc-dd05-4a42-b028-97b67e20ef13': '该清单同时包括机构职责、勘察设计方案和拟投入人员。本章只完整展开机构与岗位/工作机制；核心方案和完整人员表由相应章节响应，不将组织管理方法视为本章已覆盖全部技术方案或人员资格。',
        '7eb20322-4e99-49bc-8885-d23fbfd6f1b6': '本章说明岗位配置与调配机制，主要人员汇总及简历表另由相应人员章节/投标附表响应。已授权的历史名单及其岗位输入存在，不代表当前资格和社保附件已核验；本章不重列姓名表不等于全项目没有人员资料。',
    }
    for response in content.get('requirement_responses', []):
        if response['requirement_id'] in notes:
            response['coverage'] = 'partial'; response['note'] = notes[response['requirement_id']]
            coverage_changes.append(response['requirement_id'])
    metadata = {'reviewer': 'GPT', 'base_revision_id': str(base.id), 'body_sha256': expected_hash,
        'method_text_reviewed': True, 'business_body_changed': False, 'claims_changed': False,
        'open_questions_changed': False, 'user_approval': False, 'whole_project_approved': False,
        'issue_decisions': decisions, 'requirement_coverage_reviewed_as_partial': coverage_changes,
        'reviewed_targets': sorted(targets), 'source_review': 'd52-review/source-org.json; source-org-shapes.json',
        'limitations': ['POC历史回放方法稿', '人员资格、当前可用性及审核审定实名配置仍待业务核实', '整本/其他项目尚未验收']}
    snapshot = deepcopy(base.input_snapshot); snapshot.setdefault('independent_review_history', []).append(metadata)
    assert content['blocks'] == base.content_json['blocks'] and content.get('claims') == base.content_json.get('claims')
    user = db.query(User).filter_by(account='alice').one()
    rev = ChapterRevision(tenant_id=base.tenant_id, chapter_id=base.chapter_id, revision=base.revision+1, base_revision=base.revision,
        content_json=content, input_snapshot=snapshot, model=base.model, prompt_version='independent-review-record-v1',
        status=base.status, source_state=base.source_state, issues=issues, open_questions=deepcopy(base.open_questions),
        sub_outline=deepcopy(base.sub_outline), created_by=user.id, input_tokens=0, output_tokens=0)
    db.add(rev); db.flush()
    audit.record(db, user, 'chapter.independent_professional_review', 'chapter', base.chapter_id, metadata)
    save(out / 'result.json', {'revision': cg.serialize_revision(rev)})
    save(out / 'decision.json', {**metadata, 'revision_id': str(rev.id), 'revision': rev.revision})
    save(out / 'final-selection.json', {str(rev.chapter_id): str(rev.id)})
    db.commit()
    print('REVIEWED', rev.id, rev.revision, 'metadata_only=True', flush=True)
