from app.services.section_generation import merge_sections
import pytest


def test_section_ids_and_references_are_remapped_without_mutating_inputs():
    part = {'blocks': [{'id': 'b1', 'type': 'paragraph', 'text': '资料复核'}],
            'claims': [{'id': 'c1', 'block_id': 'b1'}],
            'requirement_responses': [{'requirement_id': 'r1', 'block_ids': ['b1'], 'coverage': 'addressed'}]}
    result = merge_sections([part, part])
    assert [x['id'] for x in result['blocks']] == ['s1b1', 's2b1']
    assert [x['block_id'] for x in result['claims']] == ['s1b1', 's2b1']
    assert result['requirement_responses'][0]['block_ids'] == ['s1b1', 's2b1']
    assert result['requirement_responses'][0]['coverage'] == 'partial'
    assert part['blocks'][0]['id'] == 'b1'


def test_dangling_reference_is_rejected():
    with pytest.raises(ValueError):
        merge_sections([{'blocks': [{'id': 'b1'}], 'claims': [{'block_id': 'missing'}]}])


def test_checkpoint_resume_and_input_change(tmp_path):
    from app.services.section_generation import generate_sections
    from types import SimpleNamespace
    calls = []
    def call(client, system, prompt, validator, **kwargs):
        calls.append(prompt)
        return {'blocks': [{'id': 'b1', 'type': 'paragraph', 'text': '方法'}]}, {'input_tokens': 1}
    client = SimpleNamespace(model='test')
    plan = [{'title': '测量'}]
    for prompt in ('same', 'same', 'changed'):
        generate_sections(call, client, 'system', prompt, plan, lambda x: None, checkpoint_dir=tmp_path)
    assert len(calls) == 2
    assert len(list(tmp_path.glob('*/001.json'))) == 2


def test_failed_section_does_not_cache_success(tmp_path):
    from app.services.section_generation import generate_sections
    from types import SimpleNamespace
    def fail(*args, **kwargs):
        raise RuntimeError('unavailable')
    with pytest.raises(RuntimeError):
        generate_sections(fail, SimpleNamespace(model='test'), 's', 'p', [{'title': '测量'}], lambda x: None, checkpoint_dir=tmp_path)
    assert not list(tmp_path.glob('*/001.json'))
    assert 'failed' in next(tmp_path.glob('*/progress.jsonl')).read_text(encoding='utf-8')


def test_snapshot_same_number_different_identity_rejected():
    from app.services.issue_state import snapshot_matches
    old = {'revisions': [{'chapter_id': 'a', 'revision': 2, 'revision_id': 'old'}]}
    new = {'revisions': [{'chapter_id': 'a', 'revision': 2, 'revision_id': 'new'}]}
    assert snapshot_matches(old, new)[0] is False


def test_precision_preserved_and_relative_difference_not_called_rounding():
    from app.services.consistency_rules import decimal_places, check_numeric_consistency
    assert decimal_places('100.00') == 2
    rows = [
        {'key': 'river_length', 'unit': 'km', 'value': '100.00', 'conditions': {'total': True}},
        {'key': 'river_length', 'unit': 'km', 'value': '50.00', 'conditions': {'segment': 1}},
        {'key': 'river_length', 'unit': 'km', 'value': '49.60', 'conditions': {'segment': 2}},
    ]
    result = check_numeric_consistency(rows)[0]
    assert result['status'] == 'conflict'
    assert result['last_digit_tolerance'] == '0.005'


def test_org_diagram_rejects_invented_parent_and_cycle():
    from app.services.org_diagram import render_org_table
    for rows in ([['甲', '乙', '']], [['甲', '乙', ''], ['乙', '甲', '']]):
        with pytest.raises(ValueError):
            render_org_table({'headers': ['岗位', '上级岗位', '职责'], 'rows': rows})


def test_plain_resource_table_is_not_interpreted_as_hierarchy():
    from app.services.org_diagram import render_org_table
    assert render_org_table({'headers': ['岗位', '职责'], 'rows': [['测量', '复测']]}) is None


def test_method_card_reaches_model_and_invalidates_cached_section(tmp_path):
    from app.services.section_generation import generate_sections
    from types import SimpleNamespace
    seen = []
    def call(client, system, prompt, validator, **kwargs):
        seen.append(system)
        return {'blocks': [{'id': 'b1', 'type': 'paragraph', 'text': '方法'}]}, {'input_tokens': 1}
    for guide in ('使用独立观测检核', '使用独立软件对算'):
        generate_sections(call, SimpleNamespace(model='test'), 's', 'p',
                          [{'title': '测量', 'guide': guide}], lambda x: None, checkpoint_dir=tmp_path)
    assert len(seen) == 2
    assert '使用独立观测检核' in seen[0]
    assert '使用独立软件对算' in seen[1]


def test_river_method_cards_do_not_leak_into_reservoir_profile():
    from app.services.section_generation import professional_sections
    from app.services.skills import load_skill
    from types import SimpleNamespace
    chapter = SimpleNamespace(title='勘察设计说明和勘察设计方案')
    river = professional_sections(load_skill(), SimpleNamespace(engineering_type='river'), chapter)
    reservoir = professional_sections(load_skill(), SimpleNamespace(engineering_type='reservoir'), chapter)
    assert any('断面' in x.get('guide', '') for x in river)
    assert not any(x.get('guide') for x in reservoir)


def test_generation_protocol_change_does_not_reuse_old_checkpoint(tmp_path, monkeypatch):
    from app.services import section_generation as sg
    from types import SimpleNamespace
    calls = []
    def call(*args, **kwargs):
        calls.append(True)
        return {'blocks': [{'id': 'b1'}]}, {}
    for version in ('old', 'new'):
        monkeypatch.setattr(sg, 'SECTION_PROTOCOL_VERSION', version)
        sg.generate_sections(call, SimpleNamespace(model='test'), 's', 'p',
                             [{'title': '测量'}], lambda x: None, checkpoint_dir=tmp_path)
    assert len(calls) == 2


def test_overview_uses_overview_structure_for_different_engineering_types():
    from app.services.section_generation import professional_sections
    from app.services.skills import load_skill, select_chapter_guidance
    from types import SimpleNamespace
    skill = load_skill()
    assert select_chapter_guidance('工程概况', skill=skill)['key'] == 'overview'
    for kind in ('river', 'reservoir'):
        sections = professional_sections(skill, SimpleNamespace(engineering_type=kind),
                                        SimpleNamespace(title='工程概况'))
        assert [x['title'] for x in sections] == ['区域背景', '工程概况', '工程区现状', '工程建设必要性']
        # point 说明综述结构；专题要求已独立到 subtopics，检查实际结构而非旧文案。
        topics = {topic['title'] for topic in sections[0]['subtopics']}
        assert {'位置境域', '地形', '气候', '水文', '社会经济概况'} <= topics
        assert '社会经济' in sections[0]['point']


def test_regular_core_generate_consumes_method_cards_without_magic_instruction(as_alice, monkeypatch, tmp_path):
    from tests.test_d8_chapters import _req, _chapter, StubLLM
    from app.services import chapter_generation as cg, section_generation as sg
    from app.services.skills import load_skill
    from types import SimpleNamespace
    created = as_alice.post('/api/v1/projects', json={
        'name': '方法卡默认生成测试', 'engineering_type': 'river', 'service_stage': '实施阶段'})
    assert created.status_code == 201
    pid = created.json()['id']
    rid = _req(pid, '提供勘察设计方法说明', status='confirmed', category='service')
    cid = _chapter(pid, [rid], title='勘察设计说明和勘察设计方案')
    sections = sg.professional_sections(load_skill(), SimpleNamespace(engineering_type='river'),
                                        SimpleNamespace(title='勘察设计说明和勘察设计方案'))
    # The active package now requires real topic bodies and method assets.
    # Keep this integration stub valid without weakening production validation.
    from app.services.method_assets import load_catalog
    catalog = load_catalog(load_skill())
    responses = []
    for section in sections:
        blocks = [{'id': 'b1', 'type': 'heading', 'level': 2, 'text': section['title']},
                  {'id': 'b2', 'type': 'paragraph', 'text': '拟核对资料，选择适用方法并独立复核后交付。'}]
        for topic in section.get('subtopics', []):
            blocks.extend([
                {'id': f'b{len(blocks)+1}', 'type': 'heading', 'level': 3, 'text': topic['title']},
                {'id': f'b{len(blocks)+2}', 'type': 'paragraph', 'text': '按任务核对输入，记录检查意见并复核提资成果。'}])
        for key in section.get('required_assets', []):
            definition = catalog[key]
            asset = {'id': f'b{len(blocks)+1}', 'type': definition['type'], 'asset_key': key,
                     'caption': definition['title'], 'applicability': '按实际资料核对适用条件后用于方法说明。'}
            if definition['kind'] == 'flow':
                asset.update(nodes=[{'id': 'input', 'label': '资料复核'}, {'id': 'check', 'label': '成果校核'}],
                             edges=[['input', 'check']])
            blocks.append(asset)
        responses.append({'blocks': blocks, 'claims': [], 'open_questions': [],
                          'requirement_responses': [{'requirement_id': rid, 'block_ids': ['b2'], 'coverage': 'partial'}]})
    stub = StubLLM(responses)
    monkeypatch.setattr(cg.settings, 'professional_sectional_generation', True)
    monkeypatch.setattr(cg, 'AnthropicCompatClient', lambda: stub)
    original = sg.generate_sections
    def isolated(*args, **kwargs):
        kwargs['checkpoint_dir'] = tmp_path
        return original(*args, **kwargs)
    monkeypatch.setattr(sg, 'generate_sections', isolated)
    result = as_alice.post(f'/api/v1/chapters/{cid}/generate', json={})
    assert result.status_code == 200, result.text
    assert len(stub.calls) == len(sections)
    assert any('平差与独立对算' in call['system'] for call in stub.calls)
    assert result.json()['revision']['sub_outline']['generation_mode'] == 'sectional'
    actual = result.json()['revision']['blocks']
    assert [b['text'] for b in actual if b['type'] == 'heading' and b['level'] == 2] == [s['title'] for s in sections]
    assert {key for s in sections for key in s.get('required_assets', [])} <= {b.get('asset_key') for b in actual}
