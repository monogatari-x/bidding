"""D41 follow-up: rev7 b15 caption/row self-consistency fix (rev8); DeepSeek writes, no manual text.

rev7 separated construction support from the design-submission stages, but the b15 caption still
claims the whole table is "within the design-submission period" while its last row is the
post-submission construction-support stage. This follow-up removes that contradiction while
keeping the table shape (headers and 5 rows) unchanged.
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
BASE = '2333e270-f658-40e7-a76e-771fa07d4fd9'
SKILL_VERSION = '1.5.30'
SKILL_HASH = '918d8d73fed4ae8cb592ab989e81bb73d2185c07fe6ccd4da6d7b98313cc7cfc'
SKILL_ROOT = OUT / 'candidate-1.5.30'

FINDINGS = {
    'b15': '表题与末行自相矛盾：表题限定为“勘察设计文件提交期内”的计划，末行却是设计文件提交后'
            '经发包人通知才启动的施工配合阶段，读起来仍像把现场服务并入文件提交期限内的投入计划。'
            '保留原表头和 5 行，不改列数；表题改为不限定提交期的分阶段人员投入计划表（如“分阶段'
            '人员投入计划表”），并让末行明确它是文件提交后另行启动的施工配合阶段（首列可写'
            '“施工配合阶段（文件提交后另行安排）”）。前四行仍只写勘察设计期内的准备、外业勘察、'
            '文件编制、成果交付阶段，各行工作内容、投入岗位、到岗安排和成果节点保持完整，'
            '不新增人员、不新增阶段、不留空单元格。',
}
FORBIDDEN = {
    'b15': ['勘察设计文件提交期内分阶段人员投入计划表'],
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
        assert 'b15' in expected and expected['b15']['type'] == 'table'
        revision = professional_repair.repair(db, user, BASE, skill['root'].parent, FINDINGS, FORBIDDEN,
            checkpoint_dir=EVIDENCE / ('d41-personnel-followup-1530-' + BASE + '-checkpoints'))
        db.commit()
        result = {'revision': cg.serialize_revision(revision)}
    (run / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    (run / 'final.txt').write_text('\n'.join(cg._block_search_text(b) for b in result['revision']['blocks']), encoding='utf-8')
    print('REVIEW_DONE', revision.revision, revision.id, 'skill', skill['version'], flush=True)


if __name__ == '__main__':
    main()
