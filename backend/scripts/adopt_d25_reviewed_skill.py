"""Adopt an independently accepted chapter's exact frozen Skill, preserving history."""
from pathlib import Path
from uuid import UUID
import json,sys,shutil
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User,ChapterRevision,SkillVersion
from app.services import skills,audit,method_assets
OUT=Path('var/quality/s2-implementation-2026-10-29')

def main():
    accepted=json.loads((OUT/'d25-independent-acceptance.json').read_text('utf-8'))
    checks=json.loads((OUT/'d25-final-mechanical-checks.json').read_text('utf-8'))
    assert accepted['decision']=='accepted_historical_proposal_chapter' and accepted['revision_id']==checks['revision_id']
    qa=json.loads(Path(checks['visual_evidence']).read_text('utf-8'))
    assert qa['visual_review_complete'] and qa['reviewed_pages']==list(range(1,qa['page_count']+1))
    old=skills.load_skill();assert old['version']=='1.5.1' and old['content_hash']=='bdc9a5520ca6c16e6cd1d53bdb34b056b955e37d5a2cf2edd8d3aace3ed488c7'
    candidate=skills.load_skill(root=OUT/'candidate-1.5.14');assert candidate['content_hash']==checks['skill_hash']
    assert not(set(old['files'])-set(candidate['files'])),'Manual merge required for unrecognized active files'
    archive=skills.snapshot_current(old)
    assert skills.hash_file_index(skills.file_index({'root':archive}))==old['content_hash'],'Existing archive differs'
    target=old['root'];new_snapshot=target/'versions'/candidate['version']
    assert not new_snapshot.exists(),'Do not overwrite an immutable snapshot'
    with SessionLocal()as db:
        user=db.query(User).filter_by(account='alice').one()
        base=db.get(ChapterRevision,UUID(checks['revision_id']))
        current=db.query(ChapterRevision).filter_by(chapter_id=base.chapter_id).order_by(ChapterRevision.revision.desc()).first()
        assert current.id==base.id and method_assets.digest(base.content_json['blocks'])==checks['body_sha256']
        active=skills.active_version_row(db);assert active.version==old['version'] and active.content_hash==old['content_hash']
        assert not db.query(SkillVersion).filter_by(skill_name=candidate['name'],version=candidate['version']).first()
        try:
            for rel in candidate['files']:
                dest=target/rel;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(candidate['root']/rel,dest)
            installed=skills.load_skill();assert installed['content_hash']==candidate['content_hash']
            row=skills.ensure_initial_version(db,installed,user)
            row.change_summary='D25 S2第5章历史投标方案内容验收通过：19专业方法、真实公式图示、46设备保真、范围时点、图册及独立校核；精确采纳候选1.5.14。其他章节及跨项目能力仍待验证，专业包保持draft。'
            saved=skills.snapshot_current(installed);assert skills.hash_file_index(skills.file_index({'root':saved}))==installed['content_hash']
            detail={'from_version':old['version'],'from_hash':old['content_hash'],'version':installed['version'],'content_hash':installed['content_hash'],
                'revision_id':str(base.id),'body_sha256':checks['body_sha256'],'validation_scope':'S2 chapter5 historical proposal methods and chapter usability',
                'acceptance_document':'docs/transfer/2026-10-30-D25第5章独立验收与Skill采纳结论-GPT.md','whole_project_approved':False,'facts_auto_confirmed':0}
            audit.record(db,user,'skill.adopt_validated_chapter','skill_version',row.id,detail)
            audit.record(db,user,'chapter.independent_content_acceptance','chapter',base.chapter_id,detail)
            db.commit()
        except Exception:
            db.rollback()
            for rel in old['files']:shutil.copy2(archive/rel,target/rel)
            for rel in set(candidate['files'])-set(old['files']):(target/rel).unlink(missing_ok=True)
            raise
    (OUT/'d25-skill-adoption.json').write_text(json.dumps(detail,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(detail,ensure_ascii=False))

if __name__=='__main__':main()
