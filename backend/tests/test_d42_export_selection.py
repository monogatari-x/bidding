"""Exact draft export selection must bind body, evidence, questions and snapshot together."""
from uuid import UUID,uuid4
import pytest
from docx import Document
from app.db import SessionLocal
from app.models import ChapterRevision
from app.services import issue_state
from tests.test_d10_export import project,_chapters,_job_row,_texts
from tests.test_d8_chapters import _block
from tests.test_d9_outline_and_regen import _revision


def _drafts(pid,cid):
    ids=[]
    for n,label in ((1,'已选稿'),(2,'试验稿')):
        sid=_block(pid,f'{label}的来源原文',page=n)
        ids.append(_revision(pid,cid,[{'id':'b1','type':'paragraph','text':f'{label}独有正文。'}],
            revision=n,claims=[{'id':'c1','block_id':'b1','source_ids':[sid],
                              'quote':f'{label}的来源原文','quote_type':'verbatim'}],
            issues=[{'code':'REVIEW','severity':'major','status':'found','message':f'{label}独有问题'}],
            questions=[{'question':f'{label}独有待办','category':'missing_fact','severity':'major'}]))
    return ids


def test_selected_old_draft_controls_all_export_content(as_alice,project):
    cid=_chapters(project,1)[0];old,new=_drafts(project,cid)
    with SessionLocal() as db:
        snapshot=issue_state.revision_snapshot([db.get(ChapterRevision,UUID(old))])
    r=as_alice.post(f'/api/v1/projects/{project}/exports',json={
        'revision_selection':{cid:old},'snapshot':snapshot})
    assert r.status_code==201,r.text
    job=r.json();manifest=job['coverage_manifest']
    assert manifest['generated_chapters'][0]['revision_id']==old
    assert manifest['generated_chapters'][0]['revision']==1
    assert manifest['snapshot']==snapshot
    assert manifest['revision_selection']=={cid:old}
    text=_texts(Document(_job_row(job['id']).file_path))
    for suffix in ('独有正文','独有问题','独有待办','的来源原文'):
        assert f'已选稿{suffix}' in text
        assert f'试验稿{suffix}' not in text
    # The normal route still exports latest and selection never changes history.
    default=as_alice.post(f'/api/v1/projects/{project}/exports',json={})
    assert default.status_code==201,default.text
    assert default.json()['coverage_manifest']['generated_chapters'][0]['revision_id']==new


@pytest.mark.parametrize('invalid',('wrong_chapter','foreign_project','missing_revision','needs_recheck'))
def test_unusable_selected_revision_is_rejected(as_alice,project,invalid):
    cid,other=_chapters(project,2);old,_=_drafts(project,cid)
    selection={cid:old}
    if invalid=='wrong_chapter':selection={other:old}
    elif invalid=='foreign_project':
        r=as_alice.post('/api/v1/projects',json={'name':'另一项目','engineering_type':'river','service_stage':'初步设计'})
        other_pid=r.json()['id'];foreign=_chapters(other_pid,1)[0]
        foreign_id=_revision(other_pid,foreign,[{'id':'b1','type':'paragraph','text':'其他项目'}])
        selection={cid:foreign_id}
    elif invalid=='missing_revision':selection={cid:str(uuid4())}
    else:
        with SessionLocal() as db:
            db.get(ChapterRevision,UUID(old)).needs_recheck=True;db.commit()
    r=as_alice.post(f'/api/v1/projects/{project}/exports',json={'revision_selection':selection})
    assert r.status_code==422,r.text
    assert r.json()['code']=='EXPORT_REVISION_SELECTION_INVALID'


def test_selected_draft_rejects_snapshot_of_latest(as_alice,project):
    cid=_chapters(project,1)[0];old,new=_drafts(project,cid)
    with SessionLocal() as db:
        snapshot=issue_state.revision_snapshot([db.get(ChapterRevision,UUID(new))])
    r=as_alice.post(f'/api/v1/projects/{project}/exports',json={
        'revision_selection':{cid:old},'snapshot':snapshot})
    assert r.status_code==422,r.text
    assert r.json()['code']=='EXPORT_SNAPSHOT_MISMATCH'
