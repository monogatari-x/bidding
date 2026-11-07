"""Record the human's replay basis without altering original conflicting quantities."""
from pathlib import Path
from datetime import datetime, timezone
from uuid import UUID, uuid5, NAMESPACE_URL
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Project, User, FactRevision, Confirmation, SourceBlock, ParseRun
from app.services import audit
from app.services.access import require_project_access
from app.services.public_research import store_source

OUT = Path('var/quality/s2-implementation-2026-10-29')
PID = UUID('8e4b86dc-af19-460d-af71-a2fa41c3d371')
DECISION = '总量按25.30km控制，分段保留原值并披露差异'
TOTAL = 'b568c2f3-a0dd-4682-b9b0-7eaeb54894dc'
COMPONENTS = ['bd3da0ff-7dde-4e93-b169-e84177d16494', '621f6de1-d757-4254-a0b3-999b73b6fecd']


def main():
    logical = uuid5(NAMESPACE_URL, f'bidding:{PID}:numeric-basis:{TOTAL}:2026-01-14')
    with SessionLocal() as db:
        user = db.query(User).filter_by(account='alice').one()
        require_project_access(db, user, PID, min_role='owner')
        project = db.query(Project).filter_by(id=PID, tenant_id=user.tenant_id).with_for_update().one()
        existing = db.query(FactRevision).filter_by(project_id=PID, logical_id=logical).first()
        if existing:
            if existing.status != 'confirmed' or not existing.confirmation_id:
                raise RuntimeError('Existing decision changed; do not overwrite')
            print(json.dumps({'changed': False, 'fact_id': str(existing.id)}, ensure_ascii=False)); return
        originals = [db.get(FactRevision, UUID(x)) for x in [TOTAL]+COMPONENTS]
        if any(f.project_id != PID for f in originals) or [f.value for f in originals] != ['25.30','10.20','14.09']:
            raise RuntimeError('Original operands changed; re-review required')
        statement = (DECISION + '。两段原值分别10.20km、14.09km，合计24.29km，与总量相差1.01km；'
                     '仅为2026-01-14历史回放采用决定，保留算术冲突和原始来源，不代表发包人正式澄清。')
        decision = {'decision': DECISION, 'as_of': '2026-01-14', 'recorded_at': datetime.now(timezone.utc).isoformat(),
                    'via': 'Codex human reply', 'question_item_id': 'call_0c454a69fee54225b1ffd5e1fa01b9c9/0'}
        ids = store_source(db, project, title='历史回放采用口径：新建堤防总量',
                           text=statement+'\n用户原句：'+DECISION, classification='redacted_allowed', role='reference')
        block = db.get(SourceBlock, UUID(ids[0]))
        run = db.get(ParseRun, block.parse_run_id)
        run.parser_id, run.status = 'human-decision', 'succeeded'
        source_ids = list(dict.fromkeys(ids+[str(x) for f in originals for x in f.source_ids or []]))
        fact = FactRevision(logical_id=logical, revision=1, tenant_id=user.tenant_id, project_id=PID,
            scope_type='project_common', key='numeric_basis_adoption', object_label='新建堤防总量历史回放采用决定',
            value_type='text', value=statement, quote=DECISION, claim_type='source_fact', source_ids=source_ids,
            status='confirmed', needs_recheck=False, conditions={'metric': 'embankment_length',
                'valid_replay_as_of': '2026-01-14', 'total_fact_id': TOTAL, 'component_fact_ids': COMPONENTS,
                'adopted_total': '25.30', 'arithmetic_conflict_resolved': False, 'historical_replay_only': True})
        db.add(fact);db.flush()
        conf = Confirmation(tenant_id=user.tenant_id, object_revision_id=fact.id, decision='confirm',
             reason='用户经Codex明确历史回放采用口径：'+DECISION, actor_id=user.id, evidence_ids=source_ids)
        db.add(conf);db.flush();fact.confirmation_id=conf.id
        audit.record(db,user,'fact.historical_basis_confirm','fact',fact.id,
             {'human_decision':decision,'operands':[TOTAL]+COMPONENTS,'arithmetic_conflict_resolved':False})
        db.commit()
        result={'changed':True,'fact_id':str(fact.id),'source_ids':source_ids,'human_decision':decision,
                'original_values_unchanged':True,'arithmetic_conflict_resolved':False}
        (OUT/'numeric-basis-adoption.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    main()
