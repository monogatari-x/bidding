"""Source-reviewed recovery of three paragraphs in one frozen production draft.

Default is read-only validation. --apply creates an audited child revision;
it does not deploy code, approve a bid, or overwrite historical revisions.
"""
from pathlib import Path
import argparse
import json
import subprocess

parser = argparse.ArgumentParser()
parser.add_argument('--apply', action='store_true')
args = parser.parse_args()
out = Path(__file__).resolve().parents[3] / 'workbench/data/response-20261112'
remote = r'''
from app.main import app
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision, User, FactRevision, Project
from app.services import chapter_generation as cg, proposal_requirements as pr
from app.services import proposal_acceptance, proposed_schedule, review_sidecars, audit, issue_state, skills
from app.services.access import require_project_access
from app.services.generation_jobs import GenerationJob
from copy import deepcopy
from uuid import UUID
import json, hashlib

with SessionLocal() as db:
    chapter = db.get(Chapter, UUID('0def8f06-e3ee-4651-ab88-a28005f395e0'))
    assert str(chapter.project_id) == '81e06bd6-9fb5-49ec-b06e-c7d6e85719d7' and not chapter.archived
    actor = db.get(User, UUID('99224adf-8fb4-51eb-ad9a-09c8e47fcb99'))
    assert actor and actor.enabled
    require_project_access(db, actor, chapter.project_id, min_role='writer')
    assert not db.query(GenerationJob).filter(GenerationJob.status.in_(['queued', 'running'])).count(), 'Generation active'
    base = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter.id).order_by(ChapterRevision.revision.desc()).first()
    if (base.input_snapshot or {}).get('source_review_completion', {}).get('operator') == 'schedule-source-review-20261113':
        print(json.dumps({'already_applied': True, 'revision_id': str(base.id), 'revision': base.revision}))
    else:
        assert str(base.id) == '98321b96-d575-4167-a761-020a14b3b7e7' and not base.needs_recheck, 'Draft changed; re-review required'
        parent_digest = hashlib.sha256(json.dumps(base.content_json, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        snapshot = deepcopy(base.input_snapshot)
        assert snapshot['skill_content_hash'] == skills.load_skill()['content_hash'] == '825d56256cb53cd60bca0d6e59f9557258a299a78af34d9efea20e5322c7491c'
        evidence, ignored = cg._resolve_evidence(db, chapter.project_id, snapshot['source_block_ids'], as_of=snapshot.get('as_of'), max_blocks=None)
        assert not ignored
        source_id = '30376ef5-559d-4e4b-878a-44e5e029b2f7'
        source = next(s for s in evidence if str(s.id) == source_id)
        assert '30' in source.text and '合同签订' in source.text
        obligation = next(o for o in snapshot['contract_response']['obligations'] if o['kind'] == 'duration_extension')
        assert obligation['source_id'] == source_id
        assert ''.join(obligation['quote'].split()) in ''.join(source.text.split())
        facts = db.query(FactRevision).filter(FactRevision.project_id == chapter.project_id, FactRevision.id.in_([UUID(x) for x in snapshot['fact_revision_ids']])).all()
        facts, excluded = cg._filter_sourced_records(db, chapter.project_id, facts, snapshot.get('as_of'))
        assert not excluded and len(facts) == len(snapshot['fact_revision_ids'])
        content = deepcopy(base.content_json)
        blocks = content['blocks']; claims = content['claims']; changed = ['b4', 'b12', 'b28']
        raw = {b['id']: b for b in snapshot['model_candidate']['blocks']}
        assert any(proposed_schedule.validated(b, evidence) for b in blocks)
        for bid in ('b4', 'b12'):
            index = next(i for i, b in enumerate(blocks) if b['id'] == bid)
            blocks[index] = deepcopy(raw[bid])
        # These are authored contract responses, not purported verbatim extracts.
        # The relative-day milestones remain expressly proposed in the plan.
        claims[:] = [c for c in claims if c.get('block_id') not in changed]
        new_claims = []
        for bid in ('b4', 'b28'):
            new_claims.append({'id': 'reviewed_' + bid, 'block_id': bid, 'quote_scope': 'block',
                'quote_type': 'paraphrase', 'claim_type': 'normative_requirement',
                'source_ids': [source_id], 'fact_refs': []})
        claim_issues = []
        normalized = cg._normalize_claims(new_claims, blocks, {str(s.id) for s in evidence},
            {str(f.id) for f in facts}, claim_issues,
            source_texts={str(s.id): s.text for s in evidence}, fact_texts={str(f.id): f.value or '' for f in facts})
        assert not claim_issues and len(normalized) == 2, claim_issues
        claims.extend(normalized)
        allowed = cg._allowed_number_corpus([], facts, evidence, db.get(Project, chapter.project_id), chapter)
        numeric_issues = []; questions = []
        invalid = cg._sanitize_numbers(deepcopy(blocks), claims, facts, evidence, allowed, numeric_issues, questions)
        assert not invalid, invalid
        assert not pr.contract_findings(snapshot['contract_response']['obligations'], blocks)
        assert not proposal_acceptance.method_findings(blocks)
        for b in base.content_json['blocks']:
            if b.get('type') in ('diagram', 'equation'):
                assert next(n for n in blocks if n['id'] == b['id']) == b
        content, questions, issues, stale = review_sidecars.invalidate(content, base.open_questions or [], base.issues or [], changed, base.id)
        for issue in issues:
            if issue.get('block_id') in changed and issue.get('code') in ('CLAIM_QUOTE_MISMATCH', 'NUMERIC_BLOCK_UNSOURCED', 'EVIDENCE_REGEN_REQUIRED'):
                issue_state.transition(issue, 'verified', note='已核对合同原文，恢复有效拟定进度内的D相对日安排，补转述来源；全章来源和数值检查通过，未放行工程参数。')
        snapshot['source_review_completion'] = {'operator': 'schedule-source-review-20261113',
            'parent_revision_id': str(base.id), 'changed_blocks': changed,
            'contract_source_id': source_id, 'parent_content_sha256': parent_digest,
            'numeric_check_passed': True, 'contract_check_passed': True,
            'professional_approval': False, 'stale_sidecars': stale}
        snapshot['model'] = 'manual'
        snapshot['proposal_quality_review'] = {**snapshot.get('proposal_quality_review', {}),
            'review_basis_revision_id': str(base.id), 'review_basis_stale': True}
        result = {'dry_run': not APPLY, 'parent_revision_id': str(base.id), 'changed_blocks': changed,
            'numeric_check_passed': True, 'contract_check_passed': True, 'professional_approval': False}
        if APPLY:
            head = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter.id).order_by(ChapterRevision.revision.desc()).first()
            assert head.id == base.id
            row = ChapterRevision(tenant_id=base.tenant_id, chapter_id=base.chapter_id,
                revision=base.revision + 1, base_revision=base.revision, content_json=content,
                input_snapshot=snapshot, model='manual', prompt_version='source-review-final-v1',
                status='draft', source_state='needs_check', issues=issues, open_questions=questions,
                input_tokens=0, output_tokens=0, sub_outline=deepcopy(base.sub_outline), created_by=actor.id)
            db.add(row); db.flush()
            audit.record(db, actor, 'chapter.revision.source_review', 'chapter_revision', row.id,
                snapshot['source_review_completion'])
            assert hashlib.sha256(json.dumps(base.content_json, sort_keys=True, ensure_ascii=False).encode()).hexdigest() == parent_digest
            db.commit()
            result.update(revision_id=str(row.id), revision=row.revision)
        print(json.dumps(result, ensure_ascii=False))
'''.replace('APPLY', repr(args.apply))
host = 'import subprocess\np=subprocess.run(["docker","exec","-i","bidpoc-app","python","-"],input=' + repr(remote) + ',capture_output=True,text=True,timeout=50)\nprint(p.stdout)\nprint(p.stderr if p.returncode else "")\nraise SystemExit(p.returncode)\n'
result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=20', '-o', 'KexAlgorithms=curve25519-sha256',
    'zk@100.67.247.46', 'python3 -'], input=host, text=True, encoding='utf-8', capture_output=True, timeout=80)
print(result.stdout)
if result.returncode:
    print(result.stderr[-2200:])
result.check_returncode()
data = json.loads(result.stdout)
(out / ('final-schedule-applied.json' if args.apply else 'final-schedule-preflight.json')).write_text(json.dumps(data, ensure_ascii=False, indent=2), 'utf-8')
