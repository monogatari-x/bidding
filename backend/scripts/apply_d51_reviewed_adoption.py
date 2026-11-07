"""Adopt only the exact reviewed package after real tests and export visual evidence.

One-time operation. Never changes frozen candidate metadata or historical drafts.
"""
from pathlib import Path
from uuid import UUID
import hashlib
import json
import shutil
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import ExportJob, SkillVersion, User
from app.services import audit, skills


def main():
    assert settings.database_url.split('?')[0].endswith('/bid_poc')
    base=Path('var/quality/s2-implementation-2026-10-29');out=base/'d51-review'
    evidence=out/'export-1552-final'
    visual=json.loads((evidence/'visual-review.json').read_text('utf-8'))
    assert visual['target_pages_complete'] and not visual['whole_book_visual_review'] and visual['blocking_layout_findings']==[]
    for name in ('package-1552-accepted-full.log','package-1552-accepted-full-pg.log'):
        value=(out/name).read_text('utf-8')
        assert '668 passed' in value and 'PYTEST_EXIT 0 FROZEN_HASH_UNCHANGED True' in value
    candidate=skills.load_skill(root=base/'candidate-1.5.52')
    assert candidate['content_hash']=='b7ffb067eefe9836789a374ba902009e7b6bf3bf349cc41155b5bc6ead6cb013'
    assert candidate['generation_evidence_review'] is False
    assert set(candidate['generation_brief_chapters'])=={'measures','difficulty','suggestions','followup'}
    old=skills.load_skill()
    assert old['version']=='1.5.39' and old['content_hash']=='e27d16f9aee146da8b949645e641e463c9f3068d85c5d63c76c9b5d6761933bc'
    assert old['root'].resolve()==(Path(__file__).resolve().parents[1]/'skills/water_design_v1').resolve()
    archive=skills.snapshot_current(old)
    assert skills.hash_file_index(skills.file_index({'root':archive}))==old['content_hash']
    job_data=json.loads((evidence/'export-job.json').read_text('utf-8'))
    assert visual['export_job_id']==job_data['id'] and visual['docx_sha256']==job_data['sha256']
    assert hashlib.sha256((evidence/'product-export.docx').read_bytes()).hexdigest()==job_data['sha256']
    decisions=json.loads((out/'professionally-repaired-20261105T000450/independent-review-final/prepared-decisions.json').read_text('utf-8'))
    selection={d['base_revision_id']:d['revision_id'] for d in decisions}
    detail={'from_version':old['version'],'version':candidate['version'],'content_hash':candidate['content_hash'],
        'reviewer':'GPT','authorization':'用户授权逐项复核并修复D43至D50；不是用户对本轮新修订的单独验收',
        'user_approval':False,'whole_project_approved':False,'historical_replay_only':True,
        'reviewed_revision_ids':[d['revision_id'] for d in decisions],
        'generation_version':'1.5.51','scope_only_followup_version':'1.5.52',
        'four_chapter_effective_guidance_unchanged':True,'semantic_automatic_rewrite_enabled':False,
        'export_job_id':job_data['id'],'export_sha256':job_data['sha256'],
        'test_counts':{'sqlite':668,'postgres':668},'visual_review':visual,
        'known_limits':['POC审阅草稿；整项目与其他项目尚未验收',
            '只验收本轮四章方法正文及明确受影响图表，未逐页看全本',
            '目录导航有缓存，页码仍需Word更新目录域',
            '实际人员/设备投入、合同通知等待核事项不因方法正文通过而关闭',
            '显式跨章映射与内容聚合覆盖仍是后续工作'],
        'review_document':'docs/transfer/2026-11-05-D51-复核修复与验收记录-GPT.md',
        'frozen_metadata_unchanged':True,'online_process_updated':False}
    with SessionLocal() as db:
        user=db.query(User).filter_by(account='alice').one()
        rows=db.query(SkillVersion).filter_by(skill_name=old['name'],status='active').all()
        assert len(rows)==1 and rows[0].version==old['version'] and rows[0].content_hash==old['content_hash']
        assert not db.query(SkillVersion).filter_by(skill_name=old['name'],version=candidate['version']).first()
        job=db.get(ExportJob,UUID(job_data['id']))
        assert job.sha256==job_data['sha256'] and hashlib.sha256(Path(job.file_path).read_bytes()).hexdigest()==job.sha256
        assert {r['revision_id'] for r in job.coverage_manifest['generated_chapters']} >= set(selection.values())
        try:
            for rel in candidate['files']:
                target=old['root']/rel;target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(candidate['root']/rel,target)
            installed=skills.load_skill()
            assert installed['content_hash']==candidate['content_hash']
            row=skills.ensure_initial_version(db,installed,user)
            row.change_summary='D51独立复核后采纳：四章前置成稿与专业规则、确定性问题驱动DeepSeek修订及专用作用域；已复核四章方法正文，整项目未批准，语义自动改稿实验关闭。'
            saved=skills.snapshot_current(installed)
            assert skills.hash_file_index(skills.file_index({'root':saved}))==installed['content_hash']
            audit.record(db,user,'skill.adopt_after_independent_review','skill_version',row.id,detail)
            db.commit()
        except Exception:
            db.rollback()
            skills.restore_snapshot(old,old['version'])
            assert skills.load_skill()['content_hash']==old['content_hash']
            raise
    (out/'1-5-52-adoption.json').write_text(json.dumps(detail,ensure_ascii=False,indent=2),'utf-8')
    print(json.dumps({'adopted':candidate['version'],'hash':candidate['content_hash'],'whole_project_approved':False},ensure_ascii=False))


if __name__=='__main__':main()
