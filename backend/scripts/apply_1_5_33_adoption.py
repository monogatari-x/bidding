"""Adopt skill 1.5.33 (chain tail of 1.5.31/32/33) after D42/D43 review evidence."""
from pathlib import Path
import json, shutil, sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User, SkillVersion
from app.services import skills, audit

OUT = Path('var/quality/s2-implementation-2026-10-29')


def main():
    old = skills.load_skill()
    assert old['version'] == '1.5.30' and old['content_hash'] == '918d8d73fed4ae8cb592ab989e81bb73d2185c07fe6ccd4da6d7b98313cc7cfc'
    record = json.loads((OUT / 'candidate-1.5.33.json').read_text('utf-8'))
    candidate = skills.load_skill(root=Path(record['root']))
    assert candidate['version'] == '1.5.33' and candidate['content_hash'] == record['content_hash']
    assert candidate['content_hash'] == '3be92fe6fb218ebc4444505edfc23ae1c535c62aeee31a26dfa494b45e646a52'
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
                'D42/D43 复核链后采纳1.5.33（链尾；1.5.31/32为中间候选保持冻结）。概况章定稿为rev41'
                '（1.5.33定向修），人员章定稿rev9；rev42为1.5.33独立首稿验证：水能配对/统计年份/'
                '保护等级/分母不明占比均首轮即避开、0内容blocker、claim全唯一；如实残留：必要性整段复述'
                '经济数据未在独立生成中执行（定向修可修）、少量段尾联系句、Hall英文残留、同指标多精度不统一，'
                '转入下轮确定性检查。程序侧（选值卡贯穿校验/明确选版导出/人员重放键修复等）随本包一并生效。'
            )
            saved = skills.snapshot_current(installed)
            assert skills.hash_file_index(skills.file_index({'root': saved})) == installed['content_hash']
            detail = {
                'from_version': old['version'],
                'version': installed['version'],
                'content_hash': installed['content_hash'],
                'action': 'skill.adopt_after_review_evidence',
                'chapter_accepted': True,
                'accepted_chapters': ['工程概况(rev41定稿)', '拟投入的勘察设计人员(rev9定稿)'],
                'final_revisions': {
                    'overview': 'ed5cd637-e87f-4675-a8fc-0a7e80ccbe34',
                    'personnel': '556558aa-959c-4aa4-a998-27f1c3daad3a',
                },
                'independent_first_draft_revision': '4a1628c7-2e2b-4920-a0b0-9c33065872f2',
                'export_job_id': '9368c181-cdf8-4cd6-a551-77ab5b25484f',
                'intermediate_candidates_kept_frozen': ['1.5.31', '1.5.32'],
                'whole_project_approved': False,
                'user_approval': '2026-11-03 用户批准D43计划（含按复核证据采纳1.5.33）',
                'review_documents': [
                    'docs/transfer/2026-11-03-D42-交底-GPT接力总结.md',
                    'backend/var/quality/s2-implementation-2026-10-29/d43-review/visual-report.md',
                    'backend/var/quality/s2-implementation-2026-10-29/d43-review/independent-1533-report.md',
                ],
                'known_residues': [
                    '必要性章独立生成仍整段复述经济数据（提示词未执行，转下轮确定性检查）',
                    '残留英文token（Hall）未被占位lint覆盖',
                    '同指标多精度不统一（10万亩vs53000亩等）',
                    '导出待确认事项板块：重复条目/内部标记外泄/p187空白页/附录[14]编号重复（d43-review/visual-report.md 12条清单）',
                    '两章全页视觉已完成，其余章节视觉留整稿验收',
                ],
            }
            audit.record(db, user, 'skill.adopt_after_review_evidence', 'skill_version', row.id, detail)
            db.commit()
        except Exception:
            db.rollback()
            for rel in old['files']:
                shutil.copy2(archive / rel, old['root'] / rel)
            raise
    (OUT / 'd43-review' / '1-5-33-adoption.json').write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'adopted': detail['version'], 'content_hash': detail['content_hash']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
