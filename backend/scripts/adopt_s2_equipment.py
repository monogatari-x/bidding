"""Adopt the user-confirmed historical replay selection, not current availability."""
from pathlib import Path
from datetime import datetime, timezone
from uuid import UUID, uuid5, NAMESPACE_URL
from zipfile import ZipFile
import xml.etree.ElementTree as E
import argparse
import hashlib
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import storage
from app.db import SessionLocal
from app.models import Project, User, Document, DocumentVersion, ParseRun, SourceBlock, FactRevision, Confirmation
from app.services import audit
from app.services.access import require_project_access

OUT = Path('var/quality/s2-implementation-2026-10-29')
PID = UUID('8e4b86dc-af19-460d-af71-a2fa41c3d371')
DECISION = '历史回放采用原表，保留型号等疑点'


def verified_inputs():
    selection = json.loads((OUT/'equipment-reference-review.json').read_text('utf-8'))
    decision = json.loads((OUT/'equipment-adoption-decision.json').read_text('utf-8'))
    if decision['decision'] != DECISION or decision['as_of'] != '2026-01-14':
        raise RuntimeError('Missing exact human adoption decision')
    if hashlib.sha256(Path(selection['source']).read_bytes()).hexdigest() != selection['source_sha256']:
        raise RuntimeError('Original reference changed')
    ns = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    with ZipFile(selection['source']) as z:
        body = E.fromstring(z.read('word/document.xml')).find('w:body', ns)
        table = body.findall('w:tbl', ns)[3]
        rows = [['\n'.join(''.join(t.text or '' for t in p.findall('.//w:t', ns))
                           for p in tc.findall('.//w:p', ns)) for tc in tr.findall('w:tc', ns)]
                for tr in table.findall('w:tr', ns)]
    if rows != selection['rows'] or len(rows) != 47 or selection['source_anchor'] != 'tbl0004':
        raise RuntimeError('Selection differs from original table')
    return selection, decision


def adopt(db, user, project, selection, decision):
    require_project_access(db, user, project.id, min_role='owner')
    db.query(Project).filter_by(id=project.id, tenant_id=user.tenant_id).with_for_update().one()
    logical = uuid5(NAMESPACE_URL, f'bidding:{project.id}:equipment-replay:{selection["source_sha256"]}')
    old = db.query(FactRevision).filter_by(project_id=project.id, logical_id=logical).first()
    if old:
        if old.status != 'confirmed' or not old.confirmation_id or old.conditions.get('valid_replay_as_of') != decision['as_of']:
            raise RuntimeError('Existing adoption state differs; do not overwrite')
        return {'changed': False, 'fact_id': str(old.id), 'source_ids': old.source_ids, 'rows': 46}
    payload = {'original_sha256': selection['source_sha256'], 'anchor': selection['source_anchor'],
               'rows': selection['rows'], 'decision': decision, 'historical_replay_only': True}
    content = json.dumps(payload, ensure_ascii=False, indent=2).encode('utf-8')
    key, sha, size = storage.save(content)
    doc = Document(tenant_id=project.tenant_id, project_id=project.id, role='reference',
                   title='历史回放资源：原正式稿拟投入设备表', classification='redacted_allowed', lifecycle_status='active')
    db.add(doc); db.flush()
    version = DocumentVersion(tenant_id=project.tenant_id, document_id=doc.id, revision=1,
         original_filename='s2-equipment-historical-selection.json', object_key=key,
         sha256=sha, size_bytes=size, mime='application/json')
    db.add(version); db.flush()
    run = ParseRun(tenant_id=project.tenant_id, document_version_id=version.id, parser_id='reference-table',
         parser_version='1', config_hash=selection['source_sha256'], status='succeeded',
         total_pages=1, parsed_pages=1, failed_pages=0, blank_pages=0)
    db.add(run); db.flush()
    note = ('仅用于2026-01-14历史回放：原正式方案拟投入设备表，共46项。用户确认原句：'
            + DECISION + '。型号按原文保留，原表未含检定和调度证明，不构成今天可投入的证明。')
    text = note + '\n原稿SHA256：' + selection['source_sha256'] + '\n锚点：tbl0004，p2601后；非Word页码。\n'
    text += '\n'.join(' | '.join(cell.replace('\n', ' / ') for cell in row) for row in selection['rows'])
    block = SourceBlock(tenant_id=project.tenant_id, parse_run_id=run.id, document_version_id=version.id,
        page_no=1, printed_page='tbl0004/p2601后', block_type='table', text=text,
        content_sha256=hashlib.sha256(text.encode('utf-8')).hexdigest(), extraction_quality='manual_verified')
    db.add(block); db.flush()
    fact = FactRevision(logical_id=logical, revision=1, tenant_id=project.tenant_id, project_id=project.id,
         scope_type='project_common', key='historical_equipment_replay_adoption', object_label='原正式方案设备表历史回放采用口径',
         value_type='text', value=note, quote=DECISION, claim_type='source_fact', source_ids=[str(block.id)],
         status='confirmed', needs_recheck=False, conditions={'historical_replay_only': True,
             'valid_replay_as_of': decision['as_of'], 'not_evidence_of_current_availability': True,
             'model_labels_unverified': True, 'source_table_anchor': 'tbl0004'})
    db.add(fact); db.flush()
    confirmation = Confirmation(tenant_id=user.tenant_id, object_revision_id=fact.id, decision='confirm',
         reason='用户经Codex确认历史回放采用原表；型号等疑点保留，不确认现时资源可用。原句：'+DECISION,
         actor_id=user.id, evidence_ids=[str(block.id)])
    db.add(confirmation); db.flush()
    fact.confirmation_id = confirmation.id
    audit.record(db, user, 'fact.historical_replay_confirm', 'fact', fact.id,
         {'human_decision': decision, 'source_sha256': selection['source_sha256'], 'anchor': 'tbl0004',
          'selected_rows': 46, 'not_current_availability': True})
    db.flush()
    return {'changed': True, 'fact_id': str(fact.id), 'confirmation_id': str(confirmation.id),
            'source_ids': [str(block.id)], 'document_id': str(doc.id), 'rows': 46,
            'historical_replay_only': True, 'as_of': decision['as_of']}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    selection, decision = verified_inputs()
    if not args.apply:
        print(json.dumps({'verified': True, 'rows': 46, 'decision': decision, 'writes': False}, ensure_ascii=False))
        return
    with SessionLocal() as db:
        user = db.query(User).filter_by(account='alice').one()
        result = adopt(db, user, db.get(Project, PID), selection, decision)
        db.commit()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    (OUT/f'equipment-adoption-{stamp}.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
