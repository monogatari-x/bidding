"""D35：rev34 定向审读修正（rev35）；配置 DeepSeek 写正文，不手工拼稿。

基线 rev34 52329594 由候选 Skill 1.5.26 生成，本脚本的写作上下文同源使用 1.5.26，
不改 app/ 代码、不动 Skill、不做整章重生成。
"""
from pathlib import Path
from datetime import datetime
import json, sys, logging, argparse
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User, ChapterRevision
from uuid import UUID
from app.services import chapter_generation as cg, professional_repair, skills

OUT = Path('var/quality/s2-implementation-2026-10-29')
EVIDENCE = OUT / 'd35-review'
BASE = '52329594-07c3-4664-8b4a-1d9f46d609cb'
SKILL_VERSION = '1.5.26'
SKILL_HASH = 'c3274dd365ad28f57b723725849440ddd1bca889fc5207cfdf941c5115b13b09'
# load_skill(root=...) 会再拼一次 skill 名，故 root 传候选目录（实际读到 candidate-1.5.26/water_design_v1）。
SKILL_ROOT = OUT / 'candidate-1.5.26'

FINDINGS = {
    's1b20': '气候专题写到气候与河流水文特征的事实为止。删除段末“是越西河治理河段防洪形势的主要气候背景”'
             '一类把气候特征直接接到本工程防洪形势上的工程联系句；保留有据的降水、河流特征描述及其引用，'
             '段末不作工程评价，也不补免责或资料边界句。',
    's1b24': '水质监测事实写完即止。删除段末“为工程河段水生态环境保护提供了基础条件”一类工程联系句；'
             '保留2024年监测频次、类别与达标率等有据事实及原引用。工程区水质与工程联系的论述只放在'
             '工程区现状与必要性部分，本段不重复。',
    's1b32': '本段相邻两句重复列示“煤炭5844万吨、赤铁矿1.2亿吨、泥炭1亿吨”。把两组矿种数据合并为一处：'
             '保留“至2010年”的年代标注，全部矿种各出现一次（含硫铁矿、白云石、磷矿、石灰石、大理石、花岗石），'
             '保留“多为无烟煤”等原有定性说明与原引用；不得整组重抄两遍，不得删去有据矿种或数据。',
    's2b5': '删除“本次投标按总量25.30km控制、分段保留各自数值的方式列示建设规模”这句关于列示与采用方式的说明。'
            '总量、分段、合计、差值四个数字写完即止，不向读者解释取数与列示方式。',
    's2b2': '本段 project_fact 类 claim 必须绑定本章给定 facts 列表中的有效 fact_id；此前引用的'
            ' f1d5f9b7 不是有效 fact_id，不得再作为 fact_refs 使用。工程地点、治理对象、规模与分段等'
            '表述按给定 facts 中对应的 project_scale/river_length 等事实引用；给定 facts 覆盖不到的表述'
            '改为不依赖 fact_refs 的写法（如保留 source_ids 的概化表述），不虚构引用、不删正文事实。',
    's3b2': '本段涉及工程对象与数量的现状表述，project_fact 类内容必须使用本章给定 facts 中的有效 fact_id'
            '作 fact_refs；facts 覆盖不到的改为定性表述，不虚构引用。既有现场调查事实与 historical_reference'
            ' 引用（含 2～5 年一遇洪水标准）保留，不新增调查结论。',
    's3b3': '同上：本段涉及工程对象与数量的现状表述，project_fact 类内容须绑定本章给定 facts 中的有效'
            ' fact_id；覆盖不到的改为定性表述，不虚构引用。既有调查事实与 historical_reference 引用保留。',
    's3b4': '同上：本段涉及工程对象与数量的现状表述，project_fact 类内容须绑定本章给定 facts 中的有效'
            ' fact_id；覆盖不到的改为定性表述，不虚构引用。既有调查事实与 historical_reference 引用保留。',
    's3b5': '同上：本段涉及工程对象与数量的现状表述，project_fact 类内容须绑定本章给定 facts 中的有效'
            ' fact_id；覆盖不到的改为定性表述，不虚构引用。既有调查事实与 historical_reference 引用保留。',
    's4b4': '必要的现状依据保留。verbatim quote 必须逐字取自本段正文且能在所引来源中逐字找到；'
            '否则改为 paraphrase（作者概括）并保留 source_ids。不新增内容，不改动本段正确论述。',
    's4b6': '必要的现状依据保留。verbatim quote 必须逐字取自本段正文且能在所引来源中逐字找到；'
            '否则改为 paraphrase（作者概括）并保留 source_ids。不新增内容，不改动本段正确论述。',
}
FORBIDDEN = {
    's1b20': ['主要气候背景'],
    's1b24': ['提供了基础条件'],
    's2b5': ['列示建设规模'],
}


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
         'findings': FINDINGS, 'forbidden_by_block': FORBIDDEN}, ensure_ascii=False, indent=2), encoding='utf-8')
    print('REVIEW_START', run, len(FINDINGS), flush=True)
    with SessionLocal() as db:
        user = db.query(User).filter_by(account='alice').one()
        baseline = db.get(ChapterRevision, UUID(BASE))
        expected = {block['id']: block for block in baseline.content_json['blocks']}
        assert all(expected[key]['type'] == 'paragraph' for key in FINDINGS), 'Review targets must be the reviewed paragraphs'
        revision = professional_repair.repair(db, user, BASE, skill['root'].parent, FINDINGS, FORBIDDEN,
            checkpoint_dir=EVIDENCE / ('d35-overview-review-1526-' + BASE + '-checkpoints'))
        db.commit()
        result = {'revision': cg.serialize_revision(revision)}
    (run / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    (run / 'final.txt').write_text('\n'.join(cg._block_search_text(b) for b in result['revision']['blocks']), encoding='utf-8')
    print('REVIEW_DONE', revision.revision, revision.id, 'skill', skill['version'], flush=True)


if __name__ == '__main__':
    main()
