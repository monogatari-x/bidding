"""Record the user's exact historical roster adoption, without changing personnel profiles."""
from pathlib import Path
from uuid import UUID,uuid5,NAMESPACE_URL
from zipfile import ZipFile
import xml.etree.ElementTree as E
import json,hashlib,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import storage
from app.db import SessionLocal
from app.models import Project,User,Document,DocumentVersion,ParseRun,SourceBlock,FactRevision,Confirmation,ExpertPerson
from app.services import audit
from app.services.access import require_project_access
OUT=Path('var/quality/s2-implementation-2026-10-29')
PID=UUID('8e4b86dc-af19-460d-af71-a2fa41c3d371')
DECISION='按原15人名单测试（推荐）'

def main():
    reference=json.loads((OUT/'reference-docx.json').read_text('utf-8'))
    assert reference['sha256']=='6309c1626c3f4c5f079f15b55600869b86b5a59fa6e474dbcdb9923d0bd9d161'
    original=Path(reference['path']);assert hashlib.sha256(original.read_bytes()).hexdigest()==reference['sha256']
    expected=next(i for i in reference['items']if i.get('anchor')=='tbl0005')['rows']
    ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    with ZipFile(original)as z:
        body=E.fromstring(z.read('word/document.xml')).find('w:body',ns)
        rows=[['\n'.join(''.join(t.text or ''for t in p.findall('.//w:t',ns))for p in tc.findall('.//w:p',ns))for tc in tr.findall('w:tc',ns)]for tr in body.findall('w:tbl',ns)[4].findall('w:tr',ns)]
    assert rows==expected and len(rows)==17 and all(len(row)==9 for row in rows[2:])
    decision={'decision':DECISION,'as_of':'2026-01-14','received_date':'2026-10-30','question':'这轮第6章测试，是否按原方案的15人名单复现，用来检查AI会不会漏人、写错属性或排错岗位？','historical_replay_only':True,'current_availability_approved':False}
    (OUT/'personnel-adoption-decision.json').write_text(json.dumps(decision,ensure_ascii=False,indent=2),encoding='utf-8')
    with SessionLocal()as db:
        user=db.query(User).filter_by(account='alice').one();project=db.get(Project,PID);require_project_access(db,user,project.id,min_role='owner')
        db.query(Project).filter_by(id=project.id,tenant_id=user.tenant_id).with_for_update().one()
        state_before={str(p.id):(p.verification_status,p.availability)for p in db.query(ExpertPerson).filter_by(tenant_id=user.tenant_id)}
        logical=uuid5(NAMESPACE_URL,f'bidding:{project.id}:personnel-replay:{reference["sha256"]}')
        old=db.query(FactRevision).filter_by(project_id=project.id,logical_id=logical).first()
        if old:
            assert old.status=='confirmed' and old.confirmation_id and old.conditions.get('valid_replay_as_of')=='2026-01-14'
            print('ALREADY_ADOPTED',old.id);return
        payload={'original_sha256':reference['sha256'],'anchor':'tbl0005','rows':rows,'decision':decision,'historical_replay_only':True}
        raw=json.dumps(payload,ensure_ascii=False,indent=2).encode();key,sha,size=storage.save(raw)
        doc=Document(tenant_id=project.tenant_id,project_id=project.id,role='reference',title='历史回放人员：原正式稿15人安排',classification='redacted_allowed',lifecycle_status='active');db.add(doc);db.flush()
        version=DocumentVersion(tenant_id=project.tenant_id,document_id=doc.id,revision=1,original_filename='s2-personnel-historical-selection.json',object_key=key,sha256=sha,size_bytes=size,mime='application/json');db.add(version);db.flush()
        run=ParseRun(tenant_id=project.tenant_id,document_version_id=version.id,parser_id='reference-table',parser_version='1',config_hash=reference['sha256'],status='succeeded',total_pages=1,parsed_pages=1,failed_pages=0,blank_pages=0);db.add(run);db.flush()
        text='仅用于2026-01-14历史方案复现测试。用户原句：'+DECISION+'。本来源证明原方案所列姓名、岗位、职称与资格字段；不证明当前资格有效或可投入，库内冲突另保留。\n原稿SHA256：'+reference['sha256']+'\n锚点tbl0005/p2690后，非Word页码。\n'+'\n'.join(' | '.join(c.replace('\n',' / ')for c in row)for row in rows)
        block=SourceBlock(tenant_id=project.tenant_id,parse_run_id=run.id,document_version_id=version.id,page_no=1,printed_page='tbl0005/p2690后',block_type='table',text=text,content_sha256=hashlib.sha256(text.encode()).hexdigest(),extraction_quality='manual_verified');db.add(block);db.flush()
        fact=FactRevision(logical_id=logical,revision=1,tenant_id=project.tenant_id,project_id=project.id,scope_type='project_common',key='historical_personnel_replay_adoption',value_type='text',object_label='原正式方案15人历史回放采用口径',value='历史回放采用原正式稿15人名单及原岗位属性，保留库内资格与身份疑点',quote=text,conditions={'valid_replay_as_of':'2026-01-14','historical_replay_only':True,'original_sha256':reference['sha256'],'anchor':'tbl0005','selected_rows':15},source_ids=[str(block.id)],status='confirmed',created_by=user.id);db.add(fact);db.flush()
        confirmation=Confirmation(tenant_id=project.tenant_id,object_revision_id=fact.id,decision='confirm',reason='用户确认历史复现采用：'+DECISION,actor_id=user.id,evidence_ids=[str(block.id)]);db.add(confirmation);db.flush();fact.confirmation_id=confirmation.id
        audit.record(db,user,'fact.historical_replay_confirm','fact',fact.id,{'human_decision':decision,'source_sha256':reference['sha256'],'anchor':'tbl0005','selected_rows':15,'not_current_availability':True})
        assert state_before=={str(p.id):(p.verification_status,p.availability)for p in db.query(ExpertPerson).filter_by(tenant_id=user.tenant_id)}
        db.commit();result={'fact_id':str(fact.id),'source_id':str(block.id),'confirmation_id':str(confirmation.id),'rows':15,'as_of':'2026-01-14','profiles_unchanged':True,'current_availability_approved':False}
    (OUT/'personnel-adoption-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':main()
