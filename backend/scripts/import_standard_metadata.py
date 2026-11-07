"""导入人工核验的公开标准元数据选集，非规范全文，按项目/时点隔离。"""
from pathlib import Path
import argparse,hashlib,json,sys
from datetime import date
from uuid import UUID
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import storage
from app.db import SessionLocal
from app.models import Project,User,Document,DocumentVersion,ParseRun,SourceBlock
from app.services.access import require_project_access
from app.services.design_basis import SCHEMA,usable_metadata
from app.services import audit


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--project',type=UUID,required=True);parser.add_argument('--as-of',required=True);parser.add_argument('--catalog',type=Path,required=True);parser.add_argument('--apply',action='store_true');args=parser.parse_args()
    catalog=json.loads(args.catalog.read_text('utf-8'));cutoff=date.fromisoformat(args.as_of)
    selected=[s for s in catalog['standards'] if date.fromisoformat(s['effective_from'])<=cutoff and (not s.get('effective_until')or cutoff<date.fromisoformat(s['effective_until']))]
    payload={'schema':SCHEMA,'as_of':args.as_of,'verified_on':catalog['verified_on'],'scope':catalog['scope'],'standards':selected}
    text=json.dumps(payload,ensure_ascii=False,indent=2)
    if not usable_metadata(text,args.as_of):raise RuntimeError('Invalid or empty verified metadata selection')
    sha=hashlib.sha256(text.encode('utf-8')).hexdigest()
    if not args.apply:print(json.dumps({'writes':False,'selected':[s['code']for s in selected],'sha256':sha},ensure_ascii=False));return
    with SessionLocal() as db:
        user=db.query(User).filter_by(account='alice').one();project=db.get(Project,args.project);require_project_access(db,user,project.id)
        prior=(db.query(SourceBlock).join(DocumentVersion,DocumentVersion.id==SourceBlock.document_version_id).join(Document,Document.id==DocumentVersion.document_id).filter(Document.project_id==project.id,Document.tenant_id==user.tenant_id,Document.role=='standard',SourceBlock.content_sha256==sha).first())
        if prior:
            prior_doc=db.get(Document,db.get(DocumentVersion,prior.document_version_id).document_id)
            if prior_doc.lifecycle_status!='active' or prior_doc.classification!='public':raise RuntimeError('Existing metadata is not usable; do not restore permissions implicitly')
            print(json.dumps({'changed':False,'block_id':str(prior.id),'sha256':sha}));return
        key,stored,size=storage.save(text.encode('utf-8'))
        has_extracts=any(s.get('verified_extracts')for s in selected)
        doc=Document(tenant_id=user.tenant_id,project_id=project.id,role='standard',title='标准核验元数据'+('及有限摘录'if has_extracts else '')+' '+args.as_of+' 非规范全文',classification='public',lifecycle_status='active');db.add(doc);db.flush()
        version=DocumentVersion(tenant_id=user.tenant_id,document_id=doc.id,revision=1,original_filename='verified-standard-metadata.json',object_key=key,sha256=stored,size_bytes=size,mime='application/json');db.add(version);db.flush()
        run=ParseRun(tenant_id=user.tenant_id,document_version_id=version.id,parser_id='verified-standard-metadata',parser_version='1',config_hash=sha,status='succeeded',total_pages=1,parsed_pages=1,failed_pages=0,blank_pages=0);db.add(run);db.flush()
        block=SourceBlock(tenant_id=user.tenant_id,parse_run_id=run.id,document_version_id=version.id,page_no=1,block_type='paragraph',text=text,content_sha256=sha,extraction_quality='manual_verified');db.add(block);db.flush()
        audit.record(db,user,'standard.metadata_import','document',doc.id,{'as_of':args.as_of,'catalog_sha256':hashlib.sha256(args.catalog.read_bytes()).hexdigest(),'metadata_only':not has_extracts,'limited_extracts':has_extracts,'selected_codes':[s['code']for s in selected]});db.commit()
        print(json.dumps({'changed':True,'document_id':str(doc.id),'block_id':str(block.id),'sha256':sha,'standards':len(selected)},ensure_ascii=False))


if __name__=='__main__':main()
