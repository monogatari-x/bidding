"""Mechanical evidence for the independent chapter review; this does not grant acceptance."""
from pathlib import Path
from uuid import UUID
from collections import Counter
from zipfile import ZipFile
import json,hashlib,sys
from lxml import etree
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User,ChapterRevision,Chapter,Project,FactRevision,RequirementRevision
from app.services import skills,professional_repair,chapter_generation as cg,method_assets
from app.services.resource_context import adopted_equipment_table
from app.services.section_generation import _display_resource_table
OUT=Path('var/quality/s2-implementation-2026-10-29')

def main():
    latest=json.loads((OUT/'scheme-latest.json').read_text('utf-8'))
    candidate=skills.load_skill(root=OUT/'candidate-1.5.14')
    expected=json.loads((OUT/'candidate-1.5.14.json').read_text('utf-8'))
    assert candidate['content_hash']==expected['content_hash']
    with SessionLocal()as db:
        rev=db.get(ChapterRevision,UUID(latest['revision_id']));chapter=db.get(Chapter,rev.chapter_id);project=db.get(Project,chapter.project_id)
        assert str(project.id)=='8e4b86dc-af19-460d-af71-a2fa41c3d371'
        current=db.query(ChapterRevision).filter_by(chapter_id=chapter.id).order_by(ChapterRevision.revision.desc()).first();assert current.id==rev.id
        snap=rev.input_snapshot;assert snap['as_of']=='2026-01-14'
        evidence,_=professional_repair.review_evidence(db,project.id,snap['source_block_ids'],[],snap['as_of'])
        for source in evidence:assert hashlib.sha256(source.text.encode()).hexdigest()==source.content_sha256
        for model,key in [(FactRevision,'fact_revision_ids'),(RequirementRevision,'requirement_revision_ids')]:
            rows=db.query(model).filter(model.id.in_([UUID(x)for x in snap[key]]),model.project_id==project.id).all();rows,excluded=cg._filter_sourced_records(db,project.id,rows,snap['as_of']);assert not excluded and len(rows)==len(snap[key])
            if model is FactRevision:facts=rows
        resource=_display_resource_table(adopted_equipment_table(db,project,facts,evidence,as_of=snap['as_of']))
        blocks=rev.content_json['blocks'];table=next(b for b in blocks if b['id']=='s18b5');assert len(table['rows'])==46
        assert [r[:4] for r in table['rows']]==[[r[c]for c in resource['columns']]for r in resource['rows']]
        assets=[b for b in blocks if b['type']in('equation','diagram')];assert Counter(b['type']for b in assets)=={'equation':3,'diagram':2}
        for b in assets:assert method_assets.validate_frozen(b)==method_assets.load_catalog(candidate)[b['asset_key']]
        base=db.query(ChapterRevision).filter_by(chapter_id=chapter.id,revision=18).one();old={b['id']:b for b in base.content_json['blocks']};changed=[b['id']for b in blocks if b!=old[b['id']]]
        assert len(blocks)==267 and len(changed)==27
        assert all(b==old[b['id']]for b in assets)
        text='\n'.join(cg._block_search_text(b)for b in blocks)
        assert all(x in text for x in ['25.30','10.20','14.09','24.29','1.01'])
        assert not any(q.get('review_basis_stale')for q in rev.open_questions)
        assert not any(r.get('review_basis_stale')for r in rev.content_json.get('requirement_responses',[]))
        body27=db.query(ChapterRevision).filter_by(chapter_id=chapter.id,revision=27).one();assert blocks==body27.content_json['blocks'] and rev.content_json['claims']==body27.content_json['claims']
        report={'revision':rev.revision,'revision_id':str(rev.id),'body_origin_revision':27,'body_sha256':method_assets.digest(blocks),'skill_version':candidate['version'],'skill_hash':candidate['content_hash'],'block_count':267,'changed_from_rev18':changed,'unchanged_from_rev18':len(blocks)-len(changed),'equipment_rows':46,'equipment_four_fields_exact':True,'assets':[{k:b[k]for k in('id','type','asset_key','asset_hash')}for b in assets],'source_count':len(evidence),'facts':len(facts),'as_of':snap['as_of'],'all_input_lifecycle_scope_and_hash_checks':True,'automatic_fact_confirmations':0,'open_questions_retained':len(rev.open_questions),'model':rev.model,'acceptance_granted_by_this_script':False}
    folder=OUT/'d25-visual-final-rev27';job=json.loads((folder/'export-job.json').read_text('utf-8'))
    assert hashlib.sha256((folder/'product-export.docx').read_bytes()).hexdigest()==job['sha256']
    with ZipFile(folder/'chapter.docx')as z:
        xml=etree.fromstring(z.read('word/document.xml'));ns={'m':'http://schemas.openxmlformats.org/officeDocument/2006/math','w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
        assert len(xml.xpath('//m:oMath',namespaces=ns))==3
        assert len(xml.xpath('//w:drawing',namespaces=ns))==2
        report['docx_native_formulas']=3;report['docx_real_diagrams']=2
    report['export_id']=job['id'];report['export_sha256']=job['sha256'];report['visual_evidence']=str(folder/'visual-qa.json')
    (OUT/'d25-final-mechanical-checks.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False))

if __name__=='__main__':main()
