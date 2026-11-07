from copy import deepcopy
from pathlib import Path
from uuid import UUID
import pytest
from docx import Document
from app.db import SessionLocal
from app.models import ChapterRevision
from app.services import method_assets as assets, skills, chapter_generation as cg
from app.services.method_asset_render import append_equation, render_diagram
from tests.test_d10_export import project, _chapters, _revision, _export, _job_row


@pytest.fixture
def catalog():
    root=Path(__file__).resolve().parents[1]/'var/quality/s2-implementation-2026-10-29/candidate-1.5.11'
    return assets.load_catalog(skills.load_skill(root=root))


def formula():
    return {'id':'eq','type':'equation','asset_key':'energy_balance','caption':'能量平衡方法式',
            'applicability':'按流态、控制断面及边界条件选用，不填项目计算值。'}


def flow():
    return {'id':'flow','type':'diagram','asset_key':'hydraulic_workflow','caption':'水力分析工作流程',
            'applicability':'仅表示拟采取的方法顺序。','nodes':[{'id':'a','label':'资料核对'},{'id':'b','label':'边界判别'},{'id':'c','label':'独立复核'}],
            'edges':[['a','b'],['b','c']]}


def test_frozen_formula_keeps_constants_but_authored_numbers_still_block(catalog):
    b=cg._normalize_blocks([formula()],[],asset_catalog=catalog)
    assert not cg._sanitize_numbers(deepcopy(b),[],[],[],set(),[],[])
    b[0]['applicability']='设计流量确定为98765m³/s'
    issues=[]
    assert cg._sanitize_numbers(b,[],[],[],set(),issues,[])
    assert any(i['severity']=='blocker' for i in issues)


@pytest.mark.parametrize('change',['unknown','formula_injection','wrong_type','no_catalog'])
def test_model_cannot_supply_an_unknown_or_modified_formula(catalog,change):
    raw=formula()
    if change=='unknown':raw['asset_key']='made_up_standard'
    if change=='formula_injection':raw['math']=['999','=','safe']
    if change=='wrong_type':raw['type']='diagram'
    with pytest.raises(ValueError):cg._normalize_blocks([raw],[],asset_catalog={}if change=='no_catalog'else catalog)


@pytest.mark.parametrize('change',['cycle','unknown','disconnected','duplicate','long_label'])
def test_invalid_flow_is_rejected_not_guessed_or_truncated(catalog,change):
    raw=flow()
    if change=='cycle':raw['edges'].append(['c','a'])
    if change=='unknown':raw['edges'].append(['c','ghost'])
    if change=='disconnected':raw['edges']=[['a','b']]
    if change=='duplicate':raw['nodes'][2]['id']='a'
    if change=='long_label':raw['nodes'][0]['label']='过长的流程节点名称'*4
    with pytest.raises(ValueError):assets.resolve(raw,catalog)


def test_frozen_formula_native_math_and_diagrams_render(catalog):
    block=assets.resolve(formula(),catalog)
    doc=Document();append_equation(doc.add_paragraph(),block)
    assert doc.element.body.xpath('.//m:oMath//m:f')
    assert doc.element.body.xpath('.//m:oMath//m:sSup')
    block['asset']['math']=['bad']
    with pytest.raises(ValueError):append_equation(doc.add_paragraph(),block)
    for raw in (flow(),{'id':'levee','type':'diagram','asset_key':'levee_functions','caption':'候选断面功能示意','applicability':'不带设计尺寸，不是定型断面。'}):
        png=render_diagram(assets.resolve(raw,catalog)).getvalue()
        assert png.startswith(b'\x89PNG\r\n\x1a\n') and len(png)>10000


def test_real_export_contains_native_equation_and_image_with_frozen_source(as_alice,project,catalog):
    cid=_chapters(project,1)[0]
    _revision(project,cid,[{'id':'p','type':'paragraph','text':'拟按资料条件组织水力分析。'},assets.resolve(formula(),catalog),assets.resolve(flow(),catalog)])
    result=_export(as_alice,project);assert result.status_code==201,result.text
    doc=Document(_job_row(result.json()['id']).file_path)
    assert doc.element.body.xpath('.//m:oMath')
    assert doc.inline_shapes
    assert any('USACE' in p.text for p in doc.paragraphs)
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    links=[r for r in doc.part.rels.values()if r.reltype==RT.HYPERLINK]
    assert any(r.is_external and r.target_ref.startswith('https://www.hec.usace.army.mil/')for r in links)
    assert not any('https://www.hec.usace.army.mil/' in p.text for p in doc.paragraphs)


def test_asset_endpoint_requires_auth_and_project_access(as_alice,as_bob,client,project,catalog):
    cid=_chapters(project,1)[0];_revision(project,cid,[assets.resolve(flow(),catalog)])
    with SessionLocal()as db:
        rev=db.query(ChapterRevision).filter_by(chapter_id=UUID(cid)).one();rid=str(rev.id)
    url=f'/api/v1/chapter-revisions/{rid}/assets/flow.png'
    assert client.get(url).status_code==401
    assert as_bob.get(url).status_code==403
    good=as_alice.get(url);assert good.status_code==200 and good.headers['content-type']=='image/png'
    assert as_alice.get(url.replace('flow.png','unknown.png')).status_code==404


@pytest.mark.parametrize('change',['frozen_formula','new_asset'])
def test_manual_edit_cannot_forge_a_frozen_method_asset(as_alice,project,catalog,change):
    cid=_chapters(project,1)[0];block=assets.resolve(formula(),catalog);_revision(project,cid,[block])
    with SessionLocal()as db:
        rev=db.query(ChapterRevision).filter_by(chapter_id=UUID(cid)).one();rid=str(rev.id)
    modified=deepcopy(block)
    if change=='frozen_formula':modified['asset']['math']=['999','=','safe']
    else:modified['id']='new_unapproved_asset'
    result=as_alice.patch(f'/api/v1/chapter-revisions/{rid}',json={'base_revision':1,'content_json':{'blocks':[modified],'claims':[]}})
    assert result.status_code==422,result.text


def test_asset_single_block_regeneration_refuses_before_model_call(as_alice,project,catalog,monkeypatch):
    from app.services import chapter_revision_ops as ops
    cid=_chapters(project,1)[0];_revision(project,cid,[assets.resolve(formula(),catalog)])
    with SessionLocal()as db:
        rev=db.query(ChapterRevision).filter_by(chapter_id=UUID(cid)).one();rid=str(rev.id)
    def forbidden():raise AssertionError('Unsupported asset editing must refuse before any model call')
    monkeypatch.setattr(ops,'AnthropicCompatClient',forbidden)
    result=as_alice.post(f'/api/v1/chapter-revisions/{rid}/blocks/eq/regenerate',json={'instruction':'调整公式标题'})
    assert result.status_code==422,result.text


def test_manual_edit_can_preserve_asset_and_change_its_caption(as_alice,project,catalog):
    cid=_chapters(project,1)[0];block=assets.resolve(formula(),catalog);_revision(project,cid,[block])
    with SessionLocal()as db:
        rev=db.query(ChapterRevision).filter_by(chapter_id=UUID(cid)).one();rid=str(rev.id)
    changed=deepcopy(block);changed['caption']='相邻控制断面的能量平衡'
    result=as_alice.patch(f'/api/v1/chapter-revisions/{rid}',json={'base_revision':1,'content_json':{'blocks':[changed],'claims':[]}})
    assert result.status_code==200,result.text
    assert result.json()['blocks'][0]['asset']==block['asset']
