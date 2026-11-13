"""Semantic requirement routing shared by planning and generation.

Tender ordinals are provenance, not chapter intent. One obligation may apply
to several chapters; retained user mappings are unioned, never silently erased.
"""
from __future__ import annotations

import re
from app.services import skills


def role(title, skill=None):
    if skill and skill.get('chapters'):
        guide = skills.select_chapter_guidance(title, skill=skill)
        if guide:
            return guide['key']
    text = re.sub(r'\s+', '', title or '')
    for key, pattern in (
        ('capability', r'履约能力|企业能力|公司业绩|类似.*业绩'),
        ('personnel', r'团队人员|拟投入.*人员|人员.*(?:配置|配备|投入)'),
        ('quality_safety', r'质量.*安全|质量.*保障|质量.*保证'),
        ('schedule', r'进度|工期'),
        ('followup', r'后续.*服务|服务.*后续'),
        ('overall', r'项目总体方案|总体.*方案'),
        ('quality', r'质量'), ('safety', r'安全'), ('secrecy', r'保密'),
        ('org', r'组织机构|机构设置|岗位职责'),
        ('difficulty', r'重难点|重点.*难点'),
        ('scheme', r'勘察设计方案|技术方案'),
    ):
        if re.search(pattern, text):
            return key
    return None


def requirement_roles(req):
    """Route by the requirement's meaning before legacy extraction category."""
    text = req.quote or ''
    category = req.category
    result = set()
    if re.search(r'业绩|中标[（(]成交[）)]通知书', text):
        result.add('capability')
    if category == 'personnel' and not re.search(r'三级复核|校审|校核', text):
        result.update(('personnel', 'org'))
    if re.search(r'人员.*(?:不能重复|不得兼任|证书|在职证明)|(?:项目|勘察|水工|水文|造价|水土保持).*负责人.*(?:职称|注册|工程师)', text):
        result.update(('personnel', 'org'))
    if re.search(r'质量|三级复核|校审|保密|知识产权', text) and not re.search(r'报价.*低于|低于.*报价', text):
        result.update(('quality', 'quality_safety', 'measures'))
        if '保密' in text or '知识产权' in text:
            result.add('secrecy')
    if re.search(r'安全保证|安全保障|勘察.*安全责任', text):
        result.update(('quality_safety', 'safety', 'measures'))
    if re.search(r'进度|总周期|服务期限|勘察设计周期|顺延', text) or category == 'schedule':
        result.update(('schedule', 'measures'))
        if category != 'scoring':
            result.update(('overall', 'scheme', 'followup'))
    if re.search(r'(?:接到|收到).*通知.*(?:小时|日内|天内)|后续服务|设计交底|隐蔽工程验收|现场.*处理', text):
        result.update(('overall', 'scheme', 'followup'))
    if re.search(r'方可.*施工图|内审合格|规划相关手续', text):
        result.update(('overall', 'scheme', 'schedule', 'quality', 'quality_safety'))
    if category == 'deliverable':
        result.update(('overall', 'scheme', 'service_scope', 'deliverables', 'schedule', 'quality', 'quality_safety'))
    if re.search(r'完成本项目勘察|勘察设计范围|项目总体方案|勘察设计思路|区域现状分析', text):
        result.update(('overall', 'scheme', 'service_scope', 'overview', 'basis_goals', 'difficulty', 'suggestions'))
    if re.search(r'国家.*(?:规范|标准|规定)|现行.*(?:标准|规范)', text) and category != 'scoring':
        result.update(('basis_goals', 'scheme', 'overall', 'quality', 'quality_safety'))
    if category in ('service', 'other') and '安全' in text:
        result.update(('safety', 'quality_safety'))
    if category == 'scoring':
        # A compound scoring row may cover multiple chapters, but a specific
        # overall-scheme row's internal "难点/后续" must not become personnel.
        for key, pattern in (('quality_safety', r'质量安全保障方案'),
                             ('schedule', r'进度保障方案'),
                             ('personnel', r'团队人员配置'),
                             ('overall', r'项目总体方案')):
            if re.search(pattern, text):
                result.add(key)
    return result


def select(title, pool, *, skill=None):
    chapter_role = role(title, skill)
    return [r for r in pool if chapter_role in requirement_roles(r)] if chapter_role else []


def enabled(skill):
    return bool(skill and skill['manifest'].get('semantic_requirement_routing'))


def route_outline(chapters, pool, *, skill):
    """Replace legacy automatic mappings; user-edited mappings are untouched here."""
    if enabled(skill):
        from app.services.document_policy import kind
        for chapter in chapters:
            if chapter.get('level') == 1 and kind(chapter['title']) != 'form':
                chapter['requirement_revision_ids'] = [str(r.id) for r in select(chapter['title'], pool, skill=skill)]
    return chapters


def contract_obligations(requirements, evidence, chapter_role):
    """Extract only known contract obligations, preserving exact source excerpts.

    Some obligations were never extracted as RequirementRevision. Read them
    from already project-scoped tender evidence, rather than inventing rows.
    """
    if chapter_role not in ('overall', 'scheme', 'followup', 'schedule', 'quality', 'quality_safety'):
        return []
    obligations = {}
    for source in evidence:
        text = source.text or ''
        patterns = [
            ('design_gate', r'承包人完成[^。\n]{0,320}方可进入施工图设计',
             ('overall', 'scheme', 'schedule', 'quality', 'quality_safety')),
            ('response_deadline', r'承包人在接到[^。\n]{0,200}?\d+\s*小时[^。\n]{0,180}意见',
             ('overall', 'scheme', 'followup')),
            ('duration_extension', r'因发包人未按约[^。\n]{0,300}双方[^。\n]{0,180}确定',
             ('overall', 'scheme', 'schedule', 'followup')),
        ]
        for kind, pattern, applies in patterns:
            match = re.search(pattern, text)
            if match and chapter_role in applies:
                obligations[kind] = {'kind': kind, 'quote': match.group(0), 'source_id': str(source.id)}
    # Requirements keep an exact response deadline even when page splitting
    # prevents matching the original sentence in an evidence block.
    for req in requirements:
        match = re.search(r'(?:接到|收到)[^。\n]{0,80}?(\d+)\s*小时[^。\n]*意见', req.quote or '')
        if match and chapter_role in ('overall', 'scheme', 'followup'):
            obligations['response_deadline'] = {'kind': 'response_deadline', 'quote': req.quote,
                'requirement_id': str(req.id), 'source_ids': [str(x) for x in req.source_ids or []]}
    return list(obligations.values())


def contract_fragment(obligations):
    if not obligations:
        return ''
    return '\n'.join(['【本章必须落实的合同原文；优先于旧蓝图的相反措辞】',
        *[str(o) for o in obligations],
        '响应时限是处理意见时限，不擅改为全部问题解决或独立到场时限。',
        '内部校审不能代替发包人内审与规划手续；不自行排除外部审查、批复用时。',
        '顺延仅按合同原因及双方确认的实际影响处理，不能扩大成统一免责。'])


def contract_findings(obligations, blocks):
    """Conservative deterministic acceptance, separate from model opinions."""
    text = '\n'.join(_block_text(b) for b in blocks if b.get('type') != 'heading')
    found = []
    for obligation in obligations:
        kind = obligation['kind']
        if kind == 'response_deadline':
            hours = re.search(r'(\d+)\s*小时', obligation['quote']).group(1)
            valid = bool(re.search(r'(?:接到|收到|接获)[^。\n]{0,80}通知[^。\n]{0,80}' + hours + r'\s*小时[^。\n]{0,140}(?:处理|回复|响应).*?意见', text))
            if not valid:
                found.append({'code': 'CONTRACT_RESPONSE_MISSING', 'severity': 'blocker',
                    'message': f'未明确接到通知后{hours}小时内作出处理意见，请核对原合同。', 'detail': obligation})
        if kind == 'design_gate':
            valid = bool(re.search(r'发包人[^。\n]{0,100}内审[^。\n]{0,100}规划[^。\n]{0,100}施工图', text))
            if not valid:
                found.append({'code': 'CONTRACT_DESIGN_GATE_MISSING', 'severity': 'blocker',
                    'message': '未完整落实发包人内审合格及规划手续后的施工图启动条件。', 'detail': obligation})
        if kind == 'duration_extension':
            for b in blocks:
                value = _block_text(b)
                if re.search(r'(?:审查|批复)[^。；\n]{0,80}(?:不纳入|不计入|不包含)[^。；\n]{0,50}(?:周期|工期)|(?:不包含|不计入)[^。；\n]{0,70}(?:外部审查|批复时间)|(?:不把|不将)[^。；\n]{0,60}(?:计入|纳入)[^。；\n]{0,60}(?:合同|总周期|总天数|总工期)', value):
                    # An explicit rejection of the exemption is not a breach.
                    if not re.search(r'不得|不能|不将|不可', value):
                        found.append({'code': 'CONTRACT_PERIOD_EXEMPTION', 'severity': 'blocker', 'block_id': b['id'],
                            'message': '正文自行将外部审查或批复时间排除在合同周期之外。', 'detail': obligation})
    return found


def _block_text(block):
    return '\n'.join([str(block.get('text') or ''), *[str(x) for x in block.get('items') or []],
        *[' | '.join(map(str, row)) for row in block.get('rows') or []]])


def supplementary_tender_ids(db, project_id):
    from sqlalchemy import or_
    from app.models import Document, DocumentVersion, SourceBlock
    return [str(row[0]) for row in db.query(SourceBlock.id)
        .join(DocumentVersion, SourceBlock.document_version_id == DocumentVersion.id)
        .join(Document, DocumentVersion.document_id == Document.id)
        .filter(Document.project_id == project_id, Document.role == 'tender',
                Document.lifecycle_status == 'active',
                or_(SourceBlock.text.contains('方可进入施工图'),
                    SourceBlock.text.contains('因发包人未按约'),
                    SourceBlock.text.contains('接到发包人通知')))
        .order_by(SourceBlock.page_no).all()]


def missing_materials(chapter_role, facts, candidates, adopted_table):
    if chapter_role not in ('personnel', 'capability'):
        return []
    corporate = [f for f in facts if f.status == 'confirmed' and f.claim_type == 'corporate_capability' and f.source_ids]
    if chapter_role == 'personnel':
        # A library candidate, even verified/available, is not a project roster.
        if adopted_table or any(re.search(r'人员|岗位|证书', f.key) for f in corporate):
            return []
        return ['本项目拟投入人员姓名与岗位对应表', '各岗位有效职称、注册执业证书及在职证明',
                '人员不重复任职和本次可投入状态确认']
    if any(re.search(r'业绩|experience|performance|track_record', f.key, re.I) for f in corporate):
        return []
    return ['符合本次评分时间和专业范围的真实业绩清单', '业绩合同或中标（成交）通知书及盖章证明',
            '联合体各方承担角色与对应业绩证明（适用时）']


def pending_draft(materials, requirements):
    return {'blocks': [
        {'id': 'b1', 'type': 'paragraph', 'text': '本章待补真实证明材料，尚未形成可提交的投标响应。'},
        {'id': 'b2', 'type': 'list', 'ordered': False, 'items': materials}],
        'claims': [],
        'open_questions': [{'question': item, 'block_id': 'b2', 'category': 'missing_material'} for item in materials],
        'requirement_responses': [{'requirement_id': str(r.id), 'block_ids': [], 'coverage': 'unaddressed',
            'note': '真实材料未补齐，尚未响应；请按原文条件提供证明。'} for r in requirements]}
