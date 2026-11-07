"""Read an adopted, scoped resource table as structured writing input, never infer stock."""
import hashlib
import json
import re
from uuid import UUID

from app import storage
from app.errors import err
from app.models import Document, DocumentVersion


def adopted_equipment_table(db, project, facts, evidence, *, as_of):
    available = {str(b.id): b for b in evidence}
    for fact in facts:
        conditions = fact.conditions or {}
        if (fact.key != 'historical_equipment_replay_adoption' or fact.status != 'confirmed'
                or not fact.confirmation_id or not as_of or conditions.get('valid_replay_as_of') != as_of):
            continue
        if fact.project_id != project.id or fact.tenant_id != project.tenant_id:
            raise err('RESOURCE_SCOPE_INVALID', '资源采用记录不属于当前项目', 422)
        sid = str((fact.source_ids or [''])[0])
        block = available.get(sid)
        if block is None:
            raise err('RESOURCE_INPUT_INCOMPLETE', '已采用的设备表没有进入证据范围，不能生成截断清单', 422)
        version = db.get(DocumentVersion, block.document_version_id)
        document = db.get(Document, version.document_id)
        if (document.project_id != project.id or document.tenant_id != project.tenant_id
                or document.lifecycle_status != 'active' or document.classification not in ('public','redacted_allowed')):
            raise err('RESOURCE_SCOPE_INVALID', '资源来源不允许用于本次输入', 422)
        content = storage.open_object(version.object_key)
        if hashlib.sha256(content).hexdigest() != version.sha256:
            raise err('RESOURCE_INPUT_CHANGED', '资源选集文件与登记hash不一致', 422)
        try:
            original = json.loads(content)['rows']
            headers = [''.join(str(x).split()) for x in original[0]]
            if headers[:5] != ['序号','设备名称','型号规格','数量','用途']:
                raise ValueError('unrecognized resource column order')
            rows = [{'设备名称': r[1].replace('\n',' / '), '型号规格': r[2].replace('\n',' / '),
                     '原表数量': r[3], '原表用途': r[4]} for r in original[1:]]
            if not rows or any(not row['设备名称'] or not row['原表数量'] for row in rows):
                raise ValueError('empty resource fields')
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            raise err('RESOURCE_INPUT_INVALID', '资源选集缺少完整的名称、规格、数量和用途字段', 422) from exc
        return {'source_id': sid, 'adoption_fact_id': str(fact.id),
                'columns': ['设备名称','型号规格','原表数量','原表用途'], 'rows': rows,
                'content_sha256': version.sha256}
    return None


def adopted_personnel_table(db, project, facts, evidence, *, as_of):
    """An adopted historical table is separate from current personnel availability."""
    available={str(b.id):b for b in evidence}
    for fact in facts:
        if (fact.key!='historical_personnel_replay_adoption' or fact.status!='confirmed'
                or not fact.confirmation_id or not as_of
                or (fact.conditions or {}).get('valid_replay_as_of')!=as_of):
            continue
        if fact.project_id!=project.id or fact.tenant_id!=project.tenant_id:
            raise err('RESOURCE_SCOPE_INVALID','人员采用记录不属于当前项目',422)
        sid=str((fact.source_ids or [''])[0]);block=available.get(sid)
        if block is None:raise err('RESOURCE_INPUT_INCOMPLETE','已采用的人员完整原表没有进入证据范围',422)
        version=db.get(DocumentVersion,block.document_version_id);doc=db.get(Document,version.document_id)
        if (doc.project_id!=project.id or doc.tenant_id!=project.tenant_id or doc.lifecycle_status!='active'
                or doc.classification not in ('public','redacted_allowed')):
            raise err('RESOURCE_SCOPE_INVALID','人员来源不允许用于本次输入',422)
        raw=storage.open_object(version.object_key)
        if hashlib.sha256(raw).hexdigest()!=version.sha256:raise err('RESOURCE_INPUT_CHANGED','人员选集hash已变化',422)
        data=json.loads(raw)
        if (not data.get('historical_replay_only') or data.get('decision',{}).get('as_of')!=as_of
                or data.get('anchor')!=(fact.conditions or {}).get('anchor')
                or data.get('original_sha256')!=(fact.conditions or {}).get('original_sha256')):
            raise err('RESOURCE_INPUT_INVALID','人员选集与采用口径不一致',422)
        rows=data.get('rows')or[];count=(fact.conditions or {}).get('selected_rows')
        if rows[:1]!=[['序号','本项目\n任职','姓名','职称','专业','执业或职业资格证明','备注']] or len(rows)-2!=count or not count or any(len(r)!=9 or not r[1]or not r[2]for r in rows[2:]):
            raise err('RESOURCE_INPUT_INVALID','人员原表字段或全量记录不完整',422)
        columns=['岗位','姓名','职称','专业','证书名称','级别','证号']
        result=[dict(zip(columns,[cell.replace('\n',' / ')for cell in r[1:8]]))for r in rows[2:]]
        return {'source_id':sid,'adoption_fact_id':str(fact.id),'columns':columns,'rows':result,
                'content_sha256':version.sha256,'historical_replay_only':True,'as_of':as_of}
    return None


def organization_role_context(db, project, facts, evidence, *, as_of):
    """Project-adopted roles for an org chart, without importing a named CV table.

    Reuses the resource reader's project/tenant/date/hash/confirmation checks.
    A historical role list is not a corporate organization or current availability.
    Preserve the source spelling; assigning reporting lines remains a design task.
    """
    table = adopted_personnel_table(db, project, facts, evidence, as_of=as_of)
    if table is None:
        return None
    counts = {}
    for row in table['rows']:
        role = ''.join(row['岗位'].replace('/', '').split())
        # Numbered technical-worker labels identify roster rows, not distinct
        # management positions. Keep the original CV table untouched.
        role = re.sub(r'^技术人员\d+$', '技术人员', role)
        counts[role] = counts.get(role, 0) + 1
    return {
        'source_id': table['source_id'], 'adoption_fact_id': table['adoption_fact_id'],
        'content_sha256': table['content_sha256'], 'as_of': table['as_of'],
        'historical_replay_only': True, 'person_count': len(table['rows']),
        'roles': [{'岗位': role, '人数': count} for role, count in counts.items()],
        'prompt': (
            '【本项目组织岗位输入（内部依据，不复述此标题或采用过程）】\n'
            '以下岗位及人数由本项目已采用的人员表投影，组织图、职责与专业接口应覆盖这些实际岗位。'
            '只使用岗位信息，不在本章重列姓名、职称、证号或整份人员表；本章不是人员简历章。'
            '不要把管理职能或公司技术支撑写成新增实名人员；兼任职能说明所依附的项目岗位。'
            '岗位输入不证明公司已有某委员会/部门，也不等于今天人员已到位或资格有效；真实核实事项留问题清单。'
            '上级关系需结合本章任务拟定，表内上级逐字对应独立行，不用“各专业负责人”等集合或斜杠组合充当父节点。\n'
            '组织表用岗位类别作节点；技术人员作为共享作业队伍，由设计/勘察负责人分派专业任务，不虚构逐人专业分组。'
            '人数为输入核对信息，不必重列人数列；如正文使用人数须引用下列source_id，不得给其他数值借用该来源。\n'
            + json.dumps({'source_id': table['source_id'], 'person_count': len(table['rows']),
                          'roles': [{'岗位': role, '人数': count} for role, count in counts.items()]}, ensure_ascii=False)
        ),
    }
