"""按项目、权限与编制时点补充已核验标准元数据和合同范围原文。"""
import json
import hashlib
from datetime import date

from app.models import Document, DocumentVersion, SourceBlock
from app.services import public_source_evidence

SCHEMA = 'verified-standard-metadata/v1'


def valid_extracts(item):
    """有限人工核验摘录必须定位原件页面，不把元数据当已核全部条款。"""
    extracts=item.get('verified_extracts',[])
    return isinstance(extracts,list) and all(
        isinstance(x,dict) and isinstance(x.get('text'),str) and 0<len(x['text'])<=600
        and isinstance(x.get('page'),int) and not isinstance(x['page'],bool) and x['page']>0
        and x.get('source_url')==item['source_url'] and x.get('clause')
        for x in extracts)


def usable_metadata(text, as_of):
    try:
        data = json.loads(text)
        cutoff = date.fromisoformat(as_of)
        if not isinstance(data, dict) or data.get('schema') != SCHEMA or data.get('as_of') != as_of:
            return False
        items = data['standards']
        return bool(items) and all(
            isinstance(item, dict) and item.get('code') and item.get('name')
            and isinstance(item.get('source_url'), str) and item['source_url'].startswith('https://')
            and date.fromisoformat(item['effective_from']) <= cutoff
            and (not item.get('effective_until') or cutoff < date.fromisoformat(item['effective_until']))
            and valid_extracts(item)
            for item in items
        )
    except (ValueError, TypeError, KeyError):
        return False


def supplemental_ids(db, project_id, as_of):
    if not as_of:
        return []
    rows = (db.query(SourceBlock, Document.role)
            .join(DocumentVersion, DocumentVersion.id == SourceBlock.document_version_id)
            .join(Document, Document.id == DocumentVersion.document_id)
            .filter(Document.project_id == project_id, Document.lifecycle_status == 'active',
                    Document.classification.in_(('public', 'redacted_allowed')),
                    Document.role.in_(('standard', 'tender', 'addendum')),
                    public_source_evidence.usable_condition(as_of))
            .order_by(Document.created_at.desc(), SourceBlock.page_no).all())
    standards, contracts = [], []
    for block, role in rows:
        if role == 'standard' and usable_metadata(block.text, as_of) and (
            hashlib.sha256(block.text.encode('utf-8')).hexdigest() == block.content_sha256
        ):
            standards.append(str(block.id))
        elif role in ('tender', 'addendum') and any(
            token in block.text.replace(' ', '').replace('\n', '')
            for token in ('设计服务包括编制设计文件和设计概算', '编制设计概算（不含',
                          '勘察设计范围包括工程范围、阶段范围和工作范围')
        ):
            contracts.append(str(block.id))
    # 不挤走已绑定的项目事实来源；调用方仍执行统一证据上限与来源有效性过滤。
    return standards[:1] + contracts[:3]
