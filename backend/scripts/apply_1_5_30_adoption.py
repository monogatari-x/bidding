"""Adopt skill 1.5.30 (chain tail of 1.5.29->1.5.30) after personnel-chapter acceptance (rev8)."""
from pathlib import Path
import json, shutil, sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User, SkillVersion
from app.services import skills, audit

OUT = Path('var/quality/s2-implementation-2026-10-29')


def main():
    old = skills.load_skill()
    assert old['version'] == '1.5.28' and old['content_hash'] == '15f89239ab53d5984b309344879cdb8d5d3d4bbf45635f6f863748929d49b9ae'
    record = json.loads((OUT / 'candidate-1.5.30.json').read_text('utf-8'))
    candidate = skills.load_skill(root=Path(record['root']))
    assert candidate['version'] == '1.5.30' and candidate['content_hash'] == record['content_hash']
    assert candidate['content_hash'] == '918d8d73fed4ae8cb592ab989e81bb73d2185c07fe6ccd4da6d7b98313cc7cfc'
    archive = skills.snapshot_current(old)
    assert skills.hash_file_index(skills.file_index({'root': archive})) == old['content_hash']
    with SessionLocal() as db:
        user = db.query(User).filter_by(account='alice').one()
        active = skills.active_version_row(db)
        assert active.version == old['version'] and active.content_hash == old['content_hash']
        assert not db.query(SkillVersion).filter_by(skill_name=candidate['name'], version=candidate['version']).first()
        try:
            for rel in candidate['files']:
                shutil.copy2(candidate['root'] / rel, old['root'] / rel)
            installed = skills.load_skill()
            assert installed['content_hash'] == candidate['content_hash']
            row = skills.ensure_initial_version(db, installed, user)
            row.change_summary = (
                '人员章验收通过后采纳1.5.30（D40~D41：1.5.19人员增量叠加到1.5.28新文风、'
                '服务期限与阶段分列规则强化；1.5.29为同链中间候选保持冻结）。'
                '人员章rev8：12项清单11过1条件过（条件项为输入侧FOREIGN_ENTITY，正文零串项目），'
                '15人×7列逐格保真、三层人数一致、claim全唯一、30日分列通过、导出222页审计全0。'
            )
            saved = skills.snapshot_current(installed)
            assert skills.hash_file_index(skills.file_index({'root': saved})) == installed['content_hash']
            detail = {
                'from_version': old['version'],
                'version': installed['version'],
                'content_hash': installed['content_hash'],
                'action': 'skill.adopt_after_chapter_acceptance',
                'chapter_accepted': True,
                'accepted_chapter': '拟投入的勘察设计人员',
                'accepted_revision_id': 'b4b6761d-2860-4af4-8843-a4030370c40c',
                'accepted_revision_no': 8,
                'export_job_id': '43ece7e6-0c7a-4ad3-a464-2d20ce150179',
                'intermediate_candidates_kept_frozen': ['1.5.29'],
                'whole_project_approved': False,
                'user_approval': '2026-11-02 用户确认人员章验收通过并批准采纳1.5.30',
                'review_documents': [
                    'docs/transfer/2026-11-02-D40-交底-GLM.md',
                    'docs/transfer/2026-11-02-D41-交底-GLM.md',
                ],
                'known_residues': [
                    '输入侧 FOREIGN_ENTITY 6条（D31已知同源，正文未出现，属人员库输入问题另线处理）',
                    '2条 open question 待业务确认（证书有效期/注册单位一致性、负责人兼任在履合同）',
                    '3条 CLAIM_VERBATIM_DOWNGRADED 已降级 paraphrase 保留来源',
                    '143/146页表后段贴边（模板段后距）',
                ],
            }
            audit.record(db, user, 'skill.adopt_after_chapter_acceptance', 'skill_version', row.id, detail)
            db.commit()
        except Exception:
            db.rollback()
            for rel in old['files']:
                shutil.copy2(archive / rel, old['root'] / rel)
            raise
    (OUT / 'd41-review' / '1-5-30-adoption.json').write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'adopted': detail['version'], 'content_hash': detail['content_hash']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
