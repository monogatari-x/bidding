from uuid import uuid4
from app.db import SessionLocal
from app.models import SkillVersion
from app.services import skills


def test_reads_exact_snapshot_without_activating(client, tmp_path, monkeypatch):
    name = 'test_' + uuid4().hex
    root = tmp_path / name / 'versions' / '1.0.0'
    root.mkdir(parents=True)
    (root / 'system.md').write_text('历史文风要求', encoding='utf8')
    index = skills.file_index({'root': root})
    with SessionLocal() as db:
        db.add(SkillVersion(skill_name=name, version='1.0.0', status='retired',
            content_hash=skills.hash_file_index(index), files_json=index))
        db.commit()
    monkeypatch.setattr(skills, 'SKILLS_DIR', tmp_path)
    url = f'/api/v1/skills/{name}/versions/1.0.0/content'
    r = client.get(url, headers={'X-POC-User': 'alice'})
    assert r.status_code == 200, r.text
    assert r.json()['status'] == 'retired'
    assert r.json()['files'][0]['content'] == '历史文风要求'
    (root / 'system.md').write_text('被改动', encoding='utf8')
    assert client.get(url, headers={'X-POC-User': 'alice'}).status_code == 409
    assert client.get(url).status_code == 401


def test_version_content_rejects_invalid_version(client):
    r = client.get('/api/v1/skills/water_design_v1/versions/not-a-version/content', headers={'X-POC-User': 'alice'})
    assert r.status_code == 422
