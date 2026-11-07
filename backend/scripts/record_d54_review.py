"""D54: record the independent text acceptance of candidate 1.6.1 safety chapter.

Metadata-only revision: business body, claims, open questions and requirement responses are
preserved byte-for-byte.  Each issue is closed only with a concrete reason tied to the repaired
text or to the re-read of the current block; the seven D53 blockers are re-checked on the body.
"""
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
from app.services import audit, chapter_generation as cg, issue_state

assert settings.database_url.split('?')[0].endswith('/bid_poc')
root = Path('var/quality/s2-implementation-2026-10-29/d54-review')
run = root / 'professionally-repaired-20261105T171009'
out = run / 'independent-review'
out.mkdir(exist_ok=False)
read = lambda p: json.loads(p.read_text('utf-8'))
save = lambda p, d: p.write_text(json.dumps(d, ensure_ascii=False, indent=2, default=str), 'utf-8')

inspection = read(run / 'fresh.json')
checks = inspection['checks']
assert not any(v for k, v in checks.items() if k != 'active_blockers'), checks
blockers = checks['active_blockers']
assert len(blockers) == 4 and all(i['code'] == 'PROFESSIONAL_REVIEW' for i in blockers)
assert all(i['status'] == 'applied' for i in blockers)
diff = read(run / 'target-diff.json')
assert len(diff) == 4 and all(r['changed'] for r in diff)
targets = {r['id'] for r in diff}
assert targets == {i['block_id'] for i in blockers}, (targets, [i['block_id'] for i in blockers])

sidecar = read(run / 'sidecar-review' / 'result.json')
base = None
with SessionLocal() as db:
    base = db.get(ChapterRevision, UUID(sidecar['revision']['id']))
    head = db.query(ChapterRevision).filter_by(chapter_id=base.chapter_id).order_by(ChapterRevision.revision.desc()).first()
    assert head.id == base.id and not base.needs_recheck
    body_hash = lambda blocks: hashlib.sha256(json.dumps(blocks, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    assert body_hash(base.content_json['blocks']) == inspection['body_sha256']
    text = {b['id']: cg._block_search_text(b) for b in base.content_json['blocks']}
    body = '\n'.join(text.values())

    # Re-read the seven D53 blockers and the D54 repair targets on the final body.
    blocker_checks = {
        'b2_no_unfounded_pit_or_platform': ('坑探' not in body and '水上平台' not in body and '爆破' not in body),
        'b12_no_subcontract_safety_joint_liability': ('分包' not in body and '连带' not in body),
        'b18_energy_isolation_and_running_restriction': ('断能' in text['s3b5'] and '禁止运转中调整皮带与传动部件' in text['s3b5']),
        'b22_no_established_slope_pit_or_water_platform': ('涉水或船测' in text['s2b4'] and '另行组织' in text['s2b4']),
        'b23_rescuer_protection_and_recovery': ('救援者自身安全' in text['s4b5'] and '严禁下水施救' in text['s4b5']
                                               and '不盲目进入井孔、基坑或坍塌区' in text['s4b5']
                                               and '复工前由项目负责人组织核验' in text['s4b7']),
        'b27_unknown_facilities_surveyed_first': ('地下管线' in text['s3b2'] and '管线探测设备扫测' in text['s3b2']),
        'b34_own_responsibility_and_office_safety': ('由我单位自费改正' in text['s5b10'] and '办公区按消防要求配置灭火器材' in text['s6b3']),
        'no_tender_phrase': ('按招标文件载明' not in body and '招标文件' not in body),
        'repair_s2b2_no_both_banks': ('两岸' not in text['s2b2'] and '沿越西河堤线' in text['s2b2']),
        'repair_s4b6_no_unsupported_investigation': ('配合有关部门调查' not in text['s4b6'] and '24小时内' in text['s4b6']),
        'repair_s5b6_no_dedicated_chapter_commitment': ('专门章节' not in text['s5b6'] and '设计说明和图纸图注' in text['s5b6']),
        'repair_s7b7_pits_conditional': ('勘探孔、探坑和试坑' not in text['s7b7'] and '探坑、试坑如按实际任务需要设置' in text['s7b7']),
    }
    assert all(blocker_checks.values()), blocker_checks

    matrix = {
        '安全组织与交底': {'verdict': 'pass', 'evidence': ['s1b2', 's1b3', 's1b4', 's1b5', 's1b6', 's1b7', 's1b8', 's1b9'],
            'note': '岗位分层、风险辨识、进场交底、班前/班中/收工核验、监护与停作报告均落到岗位和记录；未增加公司安全办或实名专职人员。'},
        '测量踏勘与临水岸坡': {'verdict': 'pass', 'evidence': ['s2b2', 's2b3', 's2b4', 's2b5'],
            'note': '先岸上观测，临水两人监护、救生衣加安全绳，涉水/船测另行确认，停作撤离与复工核验齐全；未写未核电压距离。'},
        '钻探试验与场地': {'verdict': 'pass', 'evidence': ['s3b2', 's3b3', 's3b4', 's3b5', 's3b6', 's3b7', 's3b8'],
            'note': '孔位与地下/架空设施核查、场地稳定与排水、装拆搬迁、回转提升、断能挂牌检修、用电、孔口防护与封孔恢复齐全。'},
        '特殊空间和环境': {'verdict': 'pass_conditional', 'evidence': ['s2b4', 's3b5', 's4b5', 's6b6'],
            'note': '本章输入未确定有限空间等特殊任务，未虚构专项规程；涉水/船测和受限区域按实际任务另行确认，禁止盲目进入井孔、基坑、坍塌区。'},
        '防汛应急与恢复': {'verdict': 'pass', 'evidence': ['s4b2', 's4b3', 's4b4', 's4b5', 's4b6', 's4b7', 's4b8'],
            'note': '预警、立即停作撤离、清点、警戒求援、救援者防护、禁止盲目施救、书面报告和复工核验齐全。'},
        '设计成果安全': {'verdict': 'pass', 'evidence': ['s5b3', 's5b4', 's5b5', 's5b6', 's5b7', 's5b9', 's5b10'],
            'note': '输入校核、专业接口、独立校审、施工安全重点图文说明、设计交底和自有责任均按本工程河道治理对象展开；未承诺独立安全专篇，未替施工监理审批。'},
        '室内生产与现场技术服务': {'verdict': 'pass', 'evidence': ['s6b3', 's6b4', 's6b6', 's6b7', 's6b9', 's6b10'],
            'note': '办公消防用电疏散、设代进场许可与防护、自身避险报告、技术核对与受控修改齐全；设计人只组织自身避险，不充当全工程停复工指挥人。'},
        '检查整改与文明环保': {'verdict': 'pass', 'evidence': ['s7b2', 's7b3', 's7b4', 's7b5', 's7b6', 's7b7'],
            'note': '检查节点、隐患责任/措施/复查、泥浆废水不直排、噪声扬尘通行、封孔撤场恢复齐全；无宿舍半军事化或扣工资内容。'},
        '整体成稿与证据': {'verdict': 'pass_with_residual', 'evidence': ['s1b1', 's5b1', 's6b1', 's7b1'],
            'note': '7个专业小节、57块、机械检查除4条已执行待复核记录外全空；claims 8条均有来源或事实，1条逐字降级为作者概括；20条待核事项保留；分包质量连带要求按跨章条款记未覆盖，不由安全方法冒充。'},
    }
    assert all(v['verdict'].startswith('pass') for v in matrix.values())

    notes = {
        ('PROFESSIONAL_REVIEW', 's2b2'): '已核对定修差异：s2b2删除无来源支撑的“两岸”，claim引文同步改为“沿越西河堤线…”，正文不再推断堤线分岸布置。',
        ('PROFESSIONAL_REVIEW', 's4b6'): '已核对定修差异：s4b6删除无来源支撑的“配合有关部门调查”，保留并引用4.5.2的紧急措施与24小时内书面报告；原无据claim已删除。',
        ('PROFESSIONAL_REVIEW', 's5b6'): '已核对定修差异：s5b6删除“专门章节”承诺，改为在设计说明和图纸图注中表达，仍保留施工安全重点图文说明；未新增专篇。',
        ('PROFESSIONAL_REVIEW', 's7b7'): '已核对定修差异：s7b7只将勘探孔列为既定封孔对象，探坑、试坑改为按实际任务需要设置时同标准处理，未写成既定工序。',
        ('CLAIM_VERBATIM_DOWNGRADED', 's5b6'): '当前引文是有来源的作者概括（合同5.4.4），不是逐字直引；降级为paraphrase正确，正文含义与来源一致，不冒充直引。',
        ('STYLE_LIST_DUMP', 's1b3'): '该段以“确认”统辖个体防护、通道退路和联络方式，是作业前检查动作，不是无动词清单。',
        ('STYLE_LIST_DUMP', 's1b6'): '该段以“核对”统辖通视、岸坡、设备、用电和防护用品，是班前核验动作，不是清单堆砌。',
        ('STYLE_LIST_DUMP', 's2b2'): '该段以“核对”统辖水位、岸坡、来水和退路，是踏勘条件核验动作；定修后已重读，仍为叙述句。',
        ('STYLE_LIST_DUMP', 's3b4'): '该段以“检查”统辖钢丝绳、制动和连接件，是班前机械检查动作，不是无动词罗列。',
        ('STYLE_LIST_DUMP', 's3b8'): '该段以“使用”统辖用电、烘箱和压力设备，是试验操作规程句，不是清单堆砌。',
        ('STYLE_LIST_DUMP', 's7b3'): '该段以“清点/确认”统辖人员、仪器、警示设施及孔口、电源、垃圾，是收工检查动作。',
        ('STYLE_LIST_DUMP', 's7b6'): '该段以“合理安排/加装/采取/设置”等动作分别控制时段、噪声、扬尘和通行，不是无动词清单。',
    }
    content = deepcopy(base.content_json); issues = deepcopy(base.issues or [])
    decisions = []
    for issue in issues:
        if issue.get('status') == 'verified':
            continue
        code, bid = issue.get('code'), issue.get('block_id')
        if code == 'SKILL_WORK_CONDITION_MISSING':
            reason = ('s5b4只要求水文提交的设计洪水成果注明控制断面和控制工况，未自行给出频率、重现期或具体工况；'
                      '规则触发不等于编造数值，当前文本无需补定值。')
        else:
            reason = notes.get((code, bid))
        assert reason, (code, bid, issue.get('message'))
        if bid in targets:
            assert bid in {r['id'] for r in diff}
        if issue.get('review_basis_stale'):
            issue['review_basis_stale'] = False
            issue['review_basis_revision_id'] = str(base.id)
        issue['summary'] = '已独立复核：' + reason
        issue_state.transition(issue, 'verified', note=reason)
        decisions.append({'code': code, 'block_id': bid, 'reason': reason})
    assert not any(i.get('severity') in ('major', 'blocker') and i.get('status') != 'verified' for i in issues), issues

    # The subcontract quality joint-liability clause is a cross-chapter contract requirement.
    # The sidecar review recorded it as unaddressed; keep that honest state instead of faking coverage.
    req = {x['requirement_id']: x for x in content.get('requirement_responses', [])}
    sub = req.get('266408c2-ed7b-4724-8865-3bebfb0ba97f')
    assert sub and sub.get('coverage') == 'unaddressed', sub
    req_coverage = {rid: x.get('coverage') for rid, x in req.items()}
    assert req_coverage['f95df51e-a7a9-4ae9-b542-cedf1852c44d'] == 'addressed'
    assert req_coverage['9bbe165f-965d-4aa5-bb7a-ed91a4d339c0'] == 'addressed'

    assert content['blocks'] == base.content_json['blocks']
    assert content.get('claims') == base.content_json.get('claims')
    assert content.get('requirement_responses') == base.content_json.get('requirement_responses')
    metadata = {
        'reviewer': 'GLM (D54 subagent)', 'base_revision_id': str(base.id), 'body_sha256': inspection['body_sha256'],
        'method_text_reviewed': True, 'business_body_changed': False, 'claims_changed': False,
        'open_questions_changed': False, 'requirement_responses_changed': False,
        'user_approval': False, 'whole_project_approved': False,
        'issue_decisions': decisions, 'blocker_checks': blocker_checks, 'matrix_acceptance': matrix,
        'requirement_coverage_reviewed': req_coverage,
        'subcontract_requirement_note': ('分包质量连带责任属合同质量/分包条款，本章不以安全方法冒充全部履约；'
                                         'sidecar审阅记为unaddressed，完整安排应由合同管理相关章节响应。'),
        'reviewed_targets': sorted(targets),
        'source_review': ['independent-161-20261105T165935/final.txt', 'professionally-repaired-20261105T171009/final.txt',
                          'professionally-repaired-20261105T171009/fresh.json',
                          'docs/2026-11-05-安全章原稿对齐验收矩阵-GPT.md'],
        'limitations': ['投标方法稿，不证明人员资格、设备到位或现场条件已核验',
                         '特殊空间/有限空间未设专项规程，因本章输入未确定该类任务；实际发生时按专项条件另行组织',
                         '整本与其他项目尚未验收'],
    }
    snapshot = deepcopy(base.input_snapshot)
    snapshot.setdefault('independent_review_history', []).append(metadata)
    user = db.query(User).filter_by(account='alice').one()
    rev = ChapterRevision(tenant_id=base.tenant_id, chapter_id=base.chapter_id, revision=base.revision + 1,
        base_revision=base.revision, content_json=content, input_snapshot=snapshot, model=base.model,
        prompt_version='independent-review-record-v1', status=base.status, source_state=base.source_state,
        issues=issues, open_questions=deepcopy(base.open_questions), sub_outline=deepcopy(base.sub_outline),
        created_by=user.id, input_tokens=0, output_tokens=0)
    db.add(rev); db.flush()
    audit.record(db, user, 'chapter.independent_professional_review', 'chapter', base.chapter_id, metadata)
    save(out / 'result.json', {'revision': cg.serialize_revision(rev)})
    save(out / 'decision.json', {**metadata, 'revision_id': str(rev.id), 'revision': rev.revision})
    save(out / 'final-selection.json', {str(rev.chapter_id): str(rev.id)})
    db.commit()
    print('REVIEWED', rev.id, rev.revision, 'metadata_only=True', flush=True)
