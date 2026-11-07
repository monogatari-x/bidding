"""D41: rev6 targeted repair (personnel chapter) with candidate 1.5.30; DeepSeek writes, no manual text.

Only the four service-period blocks (b13-b16) and the minor items (b5/b6/b18) are targets.
rev6 stays read-only; this run adds a new revision. No app/ change, no full regeneration.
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
EVIDENCE = OUT / 'd41-review'
BASE = 'b3cc971a-2793-42f4-a977-b0076aebd1be'
SKILL_VERSION = '1.5.30'
SKILL_HASH = '918d8d73fed4ae8cb592ab989e81bb73d2185c07fe6ccd4da6d7b98313cc7cfc'
# load_skill(root=...) 会再拼一次 skill 名，故 root 传候选目录（实际读到 candidate-1.5.30/water_design_v1）。
SKILL_ROOT = OUT / 'candidate-1.5.30'

FINDINGS = {
    'b13': '本段把 30 日写成覆盖准备、外业勘察、设计、现场服务的全过程服务期限，并把人员投入'
            '安排笼统地“以服务期限为约束编制”。按招标事实拆开：招标给定的期限只对应勘察设计文件'
            '的编制与提交，本段只安排准备、外业勘察、文件编制到提交这几个勘察设计期内阶段的到岗与'
            '工作，不写现场服务。期限的起算与适用按招标文件对应条款直接陈述，删去“根据招标文件载明”'
            '这类前置套语；不新增其他期限口径，不写取数或资料边界说明。',
    'b14': '本段前半的文件编制阶段保留。删除“现场服务不占用勘察设计文件提交期限之外的其他阶段”'
            '这类语义倒置句。现场服务（施工配合）另起一句独立表述：写明设计文件提交后进入该阶段、'
            '由项目负责人和设计负责人统筹、按发包人书面通知或现场安排组织相应专业负责人和技术人员'
            '到场、承担设计交底、施工配合和验收服务；不并入勘察设计文件提交期限，不写与期限的'
            '包含或排除关系。',
    'b15': '本表是勘察设计文件提交期限内的分阶段人员投入计划，不得把现场服务阶段并列其中。'
            '必须保留原表头和 5 行，不得增删行、不改列数；表题改为只指勘察设计期的投入计划，'
            '准备、外业勘察、文件编制、成果交付四行只写勘察设计期内的阶段；末行改为设计文件提交后'
            '的施工配合阶段，写明其启动条件（设计文件提交并经发包人书面通知）和该阶段投入岗位、'
            '配合内容与成果记录。表格单元格内表述完整，不留空。',
    'b16': '把“项目负责人和设计负责人在服务期内保持稳定在岗”“各专业负责人在本专业工作期间'
            '全程在场”改为分阶段表述：勘察设计文件提交期内项目负责人和设计负责人保持稳定在岗、'
            '各专业负责人在本专业工作期间在场；设计文件提交后的施工配合阶段按发包人通知安排'
            '人员到场并保持相对固定。保留动态调配、关键岗位不缺位和人员更换需报发包人的原有要求，'
            '不把施工配合期并入服务期，不新增人员或承诺。',
    'b5': '造价专业负责人姜辉的职责中，“负责工程量清单和投资估算编制”读起来像新增未购买的'
            '估算成果。按合同已购阶段口径弱化：工程量清单编制保留，投资估算改为按合同已购阶段'
            '确定编制原则和取费依据这类表述，不声称新增投资估算或可研成果。其余岗位职责原样保留。',
    'b6': '本段开头“根据招标文件载明，”是防御性前置套语。删去该套语，把质量标准、勘察设计'
            '文件质量和施工安全要求、保障作业人员安全和预防生产安全事故的措施建议等要求改为直接'
            '陈述；本段其余内容和责任表述不变，不新增免责或资料边界句。',
    'b18': '本段“水文专业负责人马翠丽具有正高级工程师职称，环境专业负责人侯晓辉具有高级工程师'
            '职称”与前句“均持有……相应级别职称证书”重复，且“高级工程师职称”在“正高级工程师职称”'
            '中再次出现，属语句重复。改写这两个分句使职称表述不重复、不嵌套（如“为正高级职称”'
            '“为高级职称”），人员姓名、岗位和职称级别不得改变；本段其余资格核验内容原样保留。',
}
FORBIDDEN = {
    'b6': ['根据招标文件载明'],
    'b13': ['根据招标文件载明'],
    'b14': ['期限之外的其他阶段'],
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
        assert all(key in expected for key in FINDINGS), 'Unknown review target'
        assert all(expected[key]['type'] == 'paragraph' for key in FINDINGS if key != 'b15'), \
            'Review targets except b15 must be paragraphs'
        assert expected['b15']['type'] == 'table'
        revision = professional_repair.repair(db, user, BASE, skill['root'].parent, FINDINGS, FORBIDDEN,
            checkpoint_dir=EVIDENCE / ('d41-personnel-review-1530-' + BASE + '-checkpoints'))
        db.commit()
        result = {'revision': cg.serialize_revision(revision)}
    (run / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    (run / 'final.txt').write_text('\n'.join(cg._block_search_text(b) for b in result['revision']['blocks']), encoding='utf-8')
    print('REVIEW_DONE', revision.revision, revision.id, 'skill', skill['version'], flush=True)


if __name__ == '__main__':
    main()
