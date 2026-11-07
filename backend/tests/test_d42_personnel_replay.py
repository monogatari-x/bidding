"""Deterministic reproduction of a random-looking personnel replay failure."""
from uuid import uuid4
from uuid import UUID
from copy import deepcopy
import pytest
from app.db import SessionLocal
from app.models import ExpertPerson
from app.services import personnel
from tests.test_personnel import admin,_payload,_import


@pytest.mark.parametrize('legacy_hex',(False,True))
def test_merge_replay_hash_with_phone_like_digits_remains_idempotent(admin,monkeypatch,legacy_hex):
    original_digest=personnel.digest
    # The suite shares a DB: each case needs a distinct forced digest.
    random_hex=uuid4().hex
    unlucky_token=('a'+'13812345678'+'b'+random_hex+'b'*19) if not legacy_hex else (
        random_hex.translate(str.maketrans('0123456789','abcdefabcd'))*2)
    assert len(unlucky_token)==64
    if not legacy_hex:assert personnel.clean_private(unlucky_token)!=unlucky_token
    def digest(value):
        if (isinstance(value,list) and len(value)==2 and isinstance(value[1],list)
            and value[1] and isinstance(value[1][0],dict) and value[1][0].get('row_index')==2):
            return unlucky_token
        return original_digest(value)
    monkeypatch.setattr(personnel,'digest',digest)
    identity='certificate-hash-'+uuid4().hex
    payload=_payload(identity_key=identity);first=_import(payload)
    second=_payload(payload['people'][0]['name'],location=2,identity_key=identity,title='工程师')
    second['people'][0]['source_refs'][0]['quote']+='，联系电话13812345678'
    assert _import(second)['merged']==1
    if legacy_hex:
        with SessionLocal() as db:
            person=db.get(ExpertPerson,UUID(first['person_ids'][0]))
            sources=deepcopy(person.sources)
            for ref in sources:
                if ref.get('row_index')==2:ref['import_record_key']=unlucky_token
            person.sources=sources;db.commit()
    assert _import(second)['skipped']==1
    response=admin.get('/api/v1/personnel/'+first['person_ids'][0])
    assert '13812345678' not in response.text  # PII protection is unchanged.
    assert len(response.json()['assignments'])==2
