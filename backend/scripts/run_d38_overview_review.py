"""D38：rev35 定向修正（rev36）；DeepSeek 写正文，不手工拼稿。

Phase 1 结论（见交底）：70 万千瓦采用 2025-05-15 越西县情（编制截止日前、较新政府来源）
作为当前县域口径；17.93 万千瓦及分河数值属截至 2010 年底的水利资源资料，按年代标注
保留为历史明细；20.2%/28.9%/46.25% 三个占比删除；保护等级无编制时点有效名录证据，只删不加。

不改 app/ 代码、不动 Skill（使用候选 1.5.27 只读）、不做整章重生成。
"""
from pathlib import Path
from datetime import datetime
import json, sys, logging, argparse
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User, ChapterRevision, FactRevision
from uuid import UUID
from app.services import chapter_generation as cg, professional_repair, skills, issue_state

OUT = Path('var/quality/s2-implementation-2026-10-29')
EVIDENCE = OUT / 'd38-review'
BASE = '9a6ceb0e-f49a-437e-a192-02a18e7cf87c'
SKILL_VERSION = '1.5.27'
SKILL_HASH = '1e2d91101ae244b6eabe456d39720576bc7c019b621cf5cffe8835f6f1fd0d0d'
# load_skill(root=...) 会再拼一次 skill 名，故 root 传候选目录（实际读到 candidate-1.5.27/water_design_v1）。
SKILL_ROOT = OUT / 'candidate-1.5.27'

FINDINGS = {
    's1b5': '本段县域自然资源综述中的水能数据采用 2025 年 5 月越西县情（越西县人民政府办公室）'
            '的当前口径：可供开发水电资源约70万千瓦。不得引入17.93万千瓦、64.16万千瓦等'
            '2010年前后水利资源资料数值，也不得写“以……为准”等取数或资料边界说明。'
            '其余矿产、国家重点生态功能区与申果庄省级大熊猫自然保护区内容保持不变。',
    's1b27': '本段只保留原资料记载的物种名称、数量（21科48种）与生态资源描述，以及申果庄'
             '省级大熊猫自然保护区的既有表述和原引用。删除“国家一类保护动物”“二类保护动物”'
             '等全部法定保护等级标注（含穿山甲等物种的等级归类），不得新增“一级”“二级”等级。'
             '没有编制时点有效的名录证据时不写等级，不凭外部知识补写。',
    's1b35': '本段水能数据来自2010年前后的水利资源资料。保留主要河流多年平均天然径流量、'
             '溶水与径流总量，以及全县水能理论蕴藏量64.16万千瓦、水能可开发量17.93万千瓦，'
             '但须在数据前明确资料年代（如“据截至2010年底的水利资源资料”）。不得改写成'
             '约70万千瓦，不得写“以……为准”或取数过程说明；保留原引用。',
    's1b36': '删除20.2%、28.9%、46.25%三个占比（分母与计算口径未明，28.9%与5.026/17.93的'
             '计算结果不符），绝对值全部保留：普雄河可开发量3.624万千瓦、越西河5.026万千瓦、'
             '漫滩河8.291万千瓦，至2010年底已开发2.46万千瓦；理论蕴藏量9.07、23.314、'
             '23.123万千瓦保留。承接上段已标明的“截至2010年底”资料年代，不再重复；'
             '不得把28.9改成28.03，不新增其他比例、占比或取数说明。',
}
FORBIDDEN = {
    's1b5': ['17.93', '64.16', '水能'],
    's1b27': ['一级', '二级', '一类', '二类', '保护动物'],
    's1b35': ['70', '20.2', '28.9', '46.25', '占全县'],
    's1b36': ['70', '20.2', '28.9', '46.25', '占全县'],
}

NEW_QUESTIONS = {
    's1b27': '生物资源段落仅保留原资料记载的物种名称、数量与生态资源描述，未标注法定保护等级；'
             '如后续需要列明等级，须逐项核对编制时点有效的国家重点保护野生动物名录并补引名录来源。',
    's1b36': '水利资源段落采用截至2010年底的水利资源资料（全县水能理论蕴藏量64.16万千瓦、'
             '可开发量17.93万千瓦及分河数值），区域背景采用2025年5月越西县情资料的可供开发'
             '水电资源约70万千瓦；两类资料年代与口径不同，正文已分别标明，后续用于设计参数时'
             '需按最新水能资源复查成果复核。',
}


def _verify_s2b2(revision, db):
    """按当前 revision 的 facts/evidence 复核 s2b2 的 claim，并如实流转旧 issue。"""
    content = revision.content_json or {}
    blocks = {b['id']: b for b in content.get('blocks', [])}
    block = blocks.get('s2b2')
    claims = [c for c in content.get('claims', []) if c.get('block_id') == 's2b2']
    snapshot = revision.input_snapshot or {}
    fact_ids = {str(x) for x in snapshot.get('fact_revision_ids', [])}
    source_ids = {str(x) for x in snapshot.get('source_block_ids', [])}
    problems = []
    if block is None:
        problems.append('s2b2 块不存在')
    for c in claims:
        if c.get('claim_type') == 'project_fact' and not c.get('fact_refs'):
            problems.append(f"{c.get('id')} 缺 fact_refs")
        for fid in c.get('fact_refs') or []:
            if str(fid) not in fact_ids:
                problems.append(f"{c.get('id')} fact_ref 不在本轮 facts")
        for sid in c.get('source_ids') or []:
            if str(sid) not in source_ids:
                problems.append(f"{c.get('id')} source_id 不在本轮 sources")
        if c.get('quote_type') == 'verbatim' and block is not None:
            text = cg._block_search_text(block)
            if str(c.get('quote') or '') not in text:
                problems.append(f"{c.get('id')} verbatim quote 不在正文")
    verified = not problems
    changed = []
    if verified:
        for issue in revision.issues or []:
            if issue.get('block_id') != 's2b2':
                continue
            if issue.get('code') in ('CLAIM_MISSING_FACT', 'CLAIM_VERBATIM_DOWNGRADED'):
                issue_state.transition(
                    issue, 'verified',
                    note='D38 复核：s2b2 的 project_fact claim 均绑定本轮有效 fact_refs；'
                         'quote_type 为 paraphrase 且 source_ids 均在本轮来源内；原问题不再命中。')
                changed.append(issue.get('code'))
    return {'block_id': 's2b2', 'claims': len(claims), 'problems': problems,
            'verified': verified, 'issues_marked_verified': changed}


def main():
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument('--tag', default='')
    args = parser.parse_args()
    skill = skills.load_skill(root=SKILL_ROOT)
    assert skill['version'] == SKILL_VERSION, skill['version']
    assert skill['content_hash'] == SKILL_HASH, skill['content_hash']
    run = EVIDENCE / ('run-' + datetime.now().strftime('%Y%m%dT%H%M%S') + (('-' + args.tag) if args.tag else ''))
    run.mkdir(parents=True, exist_ok=False)
    (run / 'findings.json').write_text(json.dumps(
        {'base_revision_id': BASE, 'skill_version': skill['version'], 'skill_hash': skill['content_hash'],
         'phase1_decision': {
             'branch': 'rule_decidable_newer_government_source',
             'current_value': {'value': 70, 'unit': '万千瓦', 'source_block': '9923018c-c163-4c96-89a6-2234b3e617f6',
                               'public_source': '99b7f64f-daf2-4cd2-a48b-c2df9223389b',
                               'published_date': '2025-05-15', 'org': '越西县人民政府办公室'},
             'historical_value': {'value': 17.93, 'unit': '万千瓦', 'source_block': '29a5b026-c7fb-488b-8014-b946b6ffde94',
                                  'era': '截至2010年底的水利资源资料', 'note': '分河数值同源，按年代标注保留'},
             'excluded_after_as_of': {'public_source': 'c836a30e-e999-44d9-a95b-edf715ddaa64',
                                      'published_date': '2026-06-01', 'reason': '晚于 as_of 2026-01-14，仅作佐证不参与择值'},
         },
         'findings': FINDINGS, 'forbidden_by_block': FORBIDDEN,
         'new_open_questions': NEW_QUESTIONS}, ensure_ascii=False, indent=2), encoding='utf-8')
    print('REVIEW_START', run, len(FINDINGS), flush=True)
    with SessionLocal() as db:
        user = db.query(User).filter_by(account='alice').one()
        baseline = db.get(ChapterRevision, UUID(BASE))
        expected = {block['id']: block for block in baseline.content_json['blocks']}
        assert all(expected[key]['type'] == 'paragraph' for key in FINDINGS), 'Review targets must be the reviewed paragraphs'
        revision = professional_repair.repair(db, user, BASE, skill['root'].parent, FINDINGS, FORBIDDEN,
            checkpoint_dir=EVIDENCE / ('d38-overview-review-1527-' + BASE + '-checkpoints'))
        db.flush()
        # 待办与修正后正文对齐：替换目标块旧问题，并绑定新 revision。
        questions = []
        for q in revision.open_questions or []:
            item = dict(q)
            if item.get('block_id') in NEW_QUESTIONS:
                item['question'] = NEW_QUESTIONS[item['block_id']]
                item['review_basis_revision_id'] = str(revision.id)
                item['review_basis_stale'] = False
            questions.append(item)
        revision.open_questions = questions
        s2b2 = _verify_s2b2(revision, db)
        db.commit()
        result = {'revision': cg.serialize_revision(revision)}
    (run / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    (run / 'final.txt').write_text('\n'.join(cg._block_search_text(b) for b in result['revision']['blocks']), encoding='utf-8')
    (run / 'postprocess.json').write_text(json.dumps(
        {'open_questions': [q for q in result['revision']['open_questions'] if q.get('block_id') in NEW_QUESTIONS],
         's2b2_recheck': s2b2}, ensure_ascii=False, indent=2), encoding='utf-8')
    print('REVIEW_DONE', revision.revision, revision.id, 'skill', skill['version'], 's2b2', s2b2['verified'], flush=True)


if __name__ == '__main__':
    main()
