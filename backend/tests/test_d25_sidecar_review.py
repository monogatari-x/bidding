from copy import deepcopy
from types import SimpleNamespace
import pytest
from app.services.sidecar_review import validate_review,normalize_optional_input_refs


@pytest.mark.parametrize('change',['valid','drop_question','duplicate','wrong_phase','made_up_quote','foreign_source','fake_approval','unknown_block','wrong_coverage'])
def test_review_cannot_invent_evidence_remove_questions_or_approve(change):
    questions=[{'question':'设备型号数量和检定状态是否有据？'},{'question':'请核验人员资格。'}]
    inputs=[{'id':'equipment:source','summary':'已列设备型号及数量，未核检定。'}]
    requirements=[SimpleNamespace(id='req')];blocks=[{'id':'b1'}]
    data={'question_reviews':[
        {'index':0,'question':'设备型号数量已列示，进场前如何核查适用检定状态？','phase':'设计资料核验','known_input_ids':['equipment:source']},
        {'index':1,'question':'人员资格是否已按招标要求核验？','phase':'投标前核验','known_input_ids':[]}],
        'requirement_responses':[{'requirement_id':'req','block_ids':['b1'],'coverage':'partial','note':'已说明工作方法，资格证明需核查。'}]}
    if change=='drop_question':data['question_reviews'].pop()
    if change=='duplicate':data['question_reviews'][1]['index']=0
    if change=='wrong_phase':data['question_reviews'][0]['phase']='全部通过'
    if change=='made_up_quote':data['question_reviews'][0]['known_information']='全部设备已检定合格'
    if change=='foreign_source':data['question_reviews'][0]['known_input_ids']=['equipment:other-project-source']
    if change=='fake_approval':data['question_reviews'][0]['approved']=True
    if change=='unknown_block':data['requirement_responses'][0]['block_ids']=['missing']
    if change=='wrong_coverage':data['requirement_responses'][0]['coverage']='approved'
    if change=='valid':validate_review(data,questions,requirements,blocks,inputs)
    else:
        with pytest.raises(ValueError):validate_review(data,questions,requirements,blocks,inputs)


def test_optional_resource_summary_removed_without_approving_or_losing_question():
    item={'index':0,'question':'施工阶段关键设备需求如何论证？','phase':'设计资料核验','known_input_ids':['equipment:source']}
    data={'question_reviews':[item],'requirement_responses':[]}
    before=item['question'];notes=normalize_optional_input_refs(data,[{'id':'equipment:source'}])
    assert notes and item['known_input_ids']==[] and item['question']==before
    validate_review(data,[{}],[],[],[{'id':'equipment:source'}])
    assert 'approved'not in item and len(data['question_reviews'])==1
