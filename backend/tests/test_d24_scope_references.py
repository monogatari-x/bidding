import pytest
from app.services import scope_lock


@pytest.mark.parametrize('text,blocked',[
    ('收集已批准的初步设计成果，核对其对本阶段设计的适用性。',False),
    ('对既有施工图资料进行复核。',False),
    ('收集已批准的施工图设计文件作为现状复核输入。',False),
    ('本项目不包括初步设计，仅开展实施阶段勘察设计。',False),
    ('编制初步设计报告并报批。',True),
    ('收集已批准的初步设计成果，并编制初步设计报告。',True),
    ('本项目不包括初步设计，但我单位承担初步设计报告编制。',True),
    ('本项目不包括初步设计但编制初步设计报告。',True),
    ('收集已批准的初步设计成果并编制施工图设计文件。',True),
    ('参考初步设计阶段行业惯例，提供施工图设计服务。',True),
    ('在施工图技术交底时说明节能措施的实施要求。',False),
    ('编制施工图并进行技术交底。',True),
    ('新增施工图技术交底图纸的编制任务。',True),
    ('在施工图技术交底时说明要求，并编制施工图设计文件。',True),
])
def test_existing_input_does_not_allow_additional_stage_commitment(text,blocked):
    issues=scope_lock.detect_scope_inflation([{'id':'b1','type':'paragraph','text':text}],[],project_stage='实施阶段')
    assert bool(issues) is blocked
