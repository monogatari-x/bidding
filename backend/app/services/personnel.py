"""人员库、历史任职与有来源的幂等导入；不把历史分工解释成当前可用。"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import Text, cast, or_, update
from sqlalchemy.orm import Session

from app.errors import err
from app.models import ExpertPerson, Membership, PersonnelAssignment, User
from app.services import audit
from app.services.skill_learning import require_skill_admin

PROFILE_FIELDS = ('name', 'organization', 'specialties', 'education', 'title', 'certificates',
                  'experience_years', 'experience_text', 'skills', 'sources', 'verification_status', 'availability',
                  'availability_note', 'notes', 'attributes')
LIST_FIELDS = {'specialties', 'certificates', 'skills', 'sources'}
AVAILABILITIES = {'unknown', 'available', 'unavailable'}
VERIFICATIONS = {'candidate', 'verified', 'disputed'}
PRIVATE_KEYS = {'id_number', 'identity_number', 'identity_card', '身份证', '身份证号码',
                'phone', 'mobile', 'telephone', 'address', '住址', '家庭住址', '联系电话',
                'birth_date', 'birthday', '出生日期', '户籍地址', '户籍所在地', '现住址'}


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def clean_private(value):
    if isinstance(value, dict):
        return {str(k): clean_private(v) for k, v in value.items() if str(k).lower() not in PRIVATE_KEYS}
    if isinstance(value, list):
        return [clean_private(v) for v in value]
    if isinstance(value, str):
        value = re.sub(r'(?<!\d)\d{17}[\dXx](?!\d)', '[证件号码已隐藏]', value)
        value = re.sub(r'(?<!\d)1[3-9]\d{9}(?!\d)', '[联系电话已隐藏]', value)
        value = re.sub(r'(?:家庭住址|户籍地址|现住址|住址|联系地址|地址)\s*[:：]\s*[^\n；;|]+',
                       '[住址已隐藏]', value)
    return value


def can_manage(db: Session, user: User) -> bool:
    if user.account == 'poc-admin':
        return True
    return db.query(Membership.id).filter(Membership.tenant_id == user.tenant_id,
        Membership.user_id == user.id, Membership.role.in_(('owner', 'admin'))).first() is not None


def require_manager(db: Session, user: User):
    # 与现有专业包等机构共享资料使用同一管理权限；不由前端声明管理员。
    require_skill_admin(db, user)


def get_person(db: Session, user: User, person_id: UUID) -> ExpertPerson:
    row = db.query(ExpertPerson).filter(ExpertPerson.tenant_id == user.tenant_id,
                                       ExpertPerson.id == person_id).first()
    if row is None:
        raise err('FORBIDDEN', '无权访问该人员档案', 403)
    if (row.attributes or {}).get('merged_into'):
        return get_person(db, user, UUID(row.attributes['merged_into']))
    return row


def _assignments(db, row):
    return db.query(PersonnelAssignment).filter(PersonnelAssignment.tenant_id == row.tenant_id,
        PersonnelAssignment.person_id == row.id).order_by(PersonnelAssignment.created_at).all()


def serialize_person(db: Session, row: ExpertPerson, *, manager: bool = False) -> dict:
    data = {field: getattr(row, field) for field in PROFILE_FIELDS}
    data.update(id=str(row.id), row_version=row.row_version, conflicts=row.conflicts or [], can_manage=manager,
        created_at=row.created_at.isoformat() if row.created_at else None,
        updated_at=row.updated_at.isoformat() if row.updated_at else None,
        assignments=[{'id': str(a.id), 'project_name': a.project_name, 'role': a.role,
                      'specialty': a.specialty, 'source_refs': a.source_refs or [], 'notes': a.notes,
                      'is_historical': True} for a in _assignments(db, row)])
    return clean_private(data)


def _contains(column, value):
    return cast(column, Text).ilike('%' + str(value).replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%', escape='\\')


def merge_people(db, user, target_id, source_ids):
    """Explicit manager consolidation; retain old IDs/import keys as redirects."""
    require_manager(db, user)
    target = get_person(db, user, target_id)
    for source_id in dict.fromkeys(source_ids):
        source = get_person(db, user, source_id)
        if source.id == target.id:
            continue
        if source.name.strip() != target.name.strip():
            raise err('PERSONNEL_MERGE_NAME', '请先核对不同姓名的身份', 422)
        conflicts = list(target.conflicts or []) + list(source.conflicts or [])
        for field in ('organization', 'education', 'title', 'experience_years', 'experience_text', 'availability_note', 'notes'):
            old, new = getattr(target, field), getattr(source, field)
            if new and old and new != old:
                conflicts.append({'field': field, 'existing': old, 'incoming': new, 'source_person_id': str(source.id)})
            elif new and not old:
                setattr(target, field, new)
        for field in LIST_FIELDS:
            combined = list(getattr(target, field) or [])
            for value in getattr(source, field) or []:
                if value not in combined:
                    combined.append(value)
            setattr(target, field, combined)
        attrs = dict(target.attributes or {})
        for key, value in (source.attributes or {}).items():
            if key not in attrs:
                attrs[key] = value
            elif attrs[key] != value:
                conflicts.append({'field': 'attributes.' + key, 'existing': attrs[key], 'incoming': value, 'source_person_id': str(source.id)})
        target.attributes = attrs
        target.conflicts = conflicts
        target.verification_status = 'disputed' if conflicts else 'candidate'
        target.availability = 'unknown'
        target.row_version += 1
        for assignment in _assignments(db, source):
            assignment.person_id = target.id
        source.attributes = {**(source.attributes or {}), 'merged_into': str(target.id)}
        source.row_version += 1
        audit.record(db, user, 'personnel.merge', 'expert_person', target.id,
                     {'source_person_id': str(source.id), 'preserved_source_record': True})
        db.flush()
    return target


def _json_contains(column, value):
    # SQLite JSON默认转义中文，PostgreSQL JSON文本可能保留中文；两种表示都匹配。
    encoded = json.dumps(str(value), ensure_ascii=True)[1:-1]
    return or_(_contains(column, value), _contains(column, encoded))


def list_people(db: Session, user: User, *, q=None, specialty=None, role=None, title=None,
                availability=None, verification_status=None, limit=50, offset=0,
                historical_project_name=None) -> dict:
    query = db.query(ExpertPerson).filter(ExpertPerson.tenant_id == user.tenant_id,
        ExpertPerson.attributes['merged_into'].as_string().is_(None))
    if historical_project_name:
        matching = db.query(PersonnelAssignment.person_id).filter(
            PersonnelAssignment.tenant_id == user.tenant_id,
            PersonnelAssignment.project_name == historical_project_name)
        query = query.filter(ExpertPerson.id.in_(matching))
    if q:
        query = query.filter(or_(*[_contains(getattr(ExpertPerson, field), q)
            for field in ('name', 'organization', 'title')],
            _json_contains(ExpertPerson.specialties, q), _json_contains(ExpertPerson.skills, q)))
    if specialty:
        query = query.filter(_json_contains(ExpertPerson.specialties, specialty))
    if title:
        query = query.filter(_contains(ExpertPerson.title, title))
    if role:
        matching = db.query(PersonnelAssignment.person_id).filter(
            PersonnelAssignment.tenant_id == user.tenant_id, _contains(PersonnelAssignment.role, role))
        query = query.filter(ExpertPerson.id.in_(matching))
    if availability:
        if availability not in AVAILABILITIES:
            raise err('PERSONNEL_FILTER_INVALID', '可投入状态不合法', 422)
        query = query.filter(ExpertPerson.availability == availability)
    if verification_status:
        if verification_status not in VERIFICATIONS:
            raise err('PERSONNEL_FILTER_INVALID', '核实状态不合法', 422)
        query = query.filter(ExpertPerson.verification_status == verification_status)
    total = query.count()
    manager = can_manage(db, user)
    rows = query.order_by(ExpertPerson.name, ExpertPerson.id).offset(max(0, offset)).limit(min(100, max(1, limit))).all()
    return {'items': [serialize_person(db, row, manager=manager) for row in rows], 'total': total, 'can_manage': manager}


def _validate_profile(data):
    if 'name' in data and (not isinstance(data['name'], str) or not data['name'].strip()):
        raise err('PERSONNEL_NAME_REQUIRED', '人员姓名不能为空', 422)
    if data.get('availability') is not None and data['availability'] not in AVAILABILITIES:
        raise err('PERSONNEL_AVAILABILITY_INVALID', '可投入状态不合法', 422)
    if data.get('verification_status') is not None and data['verification_status'] not in VERIFICATIONS:
        raise err('PERSONNEL_VERIFICATION_INVALID', '核实状态不合法', 422)
    if data.get('experience_years') is not None:
        years = data['experience_years']
        if isinstance(years, bool) or not isinstance(years, int) or not 0 <= years <= 100:
            raise err('PERSONNEL_EXPERIENCE_INVALID', '从业年数必须是0至100的整数', 422)
    for field in LIST_FIELDS:
        if field in data and not isinstance(data[field], list):
            raise err('PERSONNEL_FIELD_INVALID', f'{field}必须为数组', 422)
    if 'attributes' in data and not isinstance(data['attributes'], dict):
        raise err('PERSONNEL_FIELD_INVALID', 'attributes必须为对象', 422)


def _append_assignments(db, user, person, assignments):
    for raw in assignments or []:
        if not isinstance(raw, dict):
            continue
        project_name = str(raw.get('project_name') or raw.get('project') or '').strip()
        role = str(raw.get('role') or raw.get('position') or raw.get('岗位') or '').strip()
        if not project_name or not role:
            continue
        refs = clean_private(raw.get('source_refs') or raw.get('sources') or [])
        token = digest([str(person.id), project_name, role, raw.get('specialty'), refs])
        if db.query(PersonnelAssignment.id).filter(PersonnelAssignment.tenant_id == user.tenant_id,
                PersonnelAssignment.import_key == token).first():
            continue
        db.add(PersonnelAssignment(tenant_id=user.tenant_id, person_id=person.id,
            project_name=project_name[:300], role=role[:200], specialty=raw.get('specialty'),
            source_refs=refs, notes=clean_private(raw.get('notes')), import_key=token, created_by=user.id))


def create_person(db: Session, user: User, data: dict, *, commit=True) -> ExpertPerson:
    require_manager(db, user)
    profile = clean_private({key: data[key] for key in PROFILE_FIELDS if key in data})
    profile.setdefault('availability', 'unknown')
    profile.setdefault('verification_status', 'candidate')
    if not profile.get('name'):
        raise err('PERSONNEL_NAME_REQUIRED', '人员姓名不能为空', 422)
    _validate_profile(profile)
    row = ExpertPerson(tenant_id=user.tenant_id, created_by=user.id, **profile)
    db.add(row)
    db.flush()
    _append_assignments(db, user, row, data.get('assignments'))
    audit.record(db, user, 'personnel.create', 'expert_person', row.id, {'fields': sorted(profile)})
    if commit:
        db.commit()
        db.refresh(row)
    return row


def update_person(db: Session, user: User, person_id: UUID, data: dict) -> ExpertPerson:
    require_manager(db, user)
    row = get_person(db, user, person_id)
    expected = data.get('row_version')
    if expected is None or expected != row.row_version:
        raise err('PERSONNEL_VERSION_CONFLICT', '人员档案已变化，请刷新后修改', 409)
    if 'assignments' in data:
        raise err('PERSONNEL_ASSIGNMENT_IMMUTABLE', '历史任职不原地覆盖，请新增来源记录', 422)
    profile = clean_private({key: data[key] for key in PROFILE_FIELDS if key in data})
    _validate_profile(profile)
    profile.update(row_version=row.row_version + 1, updated_at=datetime.now(timezone.utc))
    result = db.execute(update(ExpertPerson).where(ExpertPerson.id == row.id,
        ExpertPerson.tenant_id == user.tenant_id, ExpertPerson.row_version == expected).values(**profile))
    if result.rowcount != 1:
        db.rollback()
        raise err('PERSONNEL_VERSION_CONFLICT', '人员档案已变化，请刷新后修改', 409)
    audit.record(db, user, 'personnel.update', 'expert_person', row.id,
        {'fields': sorted(key for key in profile if key not in ('updated_at', 'row_version')), 'base_version': expected})
    db.commit()
    db.refresh(row)
    return row


def query_for_ai(db: Session, user: User, **filters) -> dict:
    result = list_people(db, user, **filters)
    for person in result['items']:
        person['usable_for_assignment'] = person['verification_status'] == 'verified' and person['availability'] == 'available'
        person['cautions'] = []
        if person['verification_status'] != 'verified':
            person['cautions'].append('人员资料尚未核实，不可写成已确认资质或已落实承诺')
        if person['availability'] != 'available':
            person['cautions'].append('当前投入状态未确认可用，不可自动承诺投入')
        if person['assignments']:
            person['cautions'].append('所列岗位来自历史方案，不代表当前项目任职或人员已到位')
    result['usage_rule'] = '仅按有来源属性检索候选；历史岗位与当前可投入状态分别判断，正式配置须负责人确认。'
    return result


def requires_personnel_roster(chapter, *, skill=None) -> bool:
    """Named resource input is for the personnel chapter, not every title with 人员.

    Use the same selected Skill as generation, including isolated evaluations.
    Missing packages fall back only to explicit personnel-input titles.
    """
    from app.services import skills
    if skill is None:
        skill, _ = skills.try_load_skill()
    title = str(chapter.title or '')
    if skill is not None:
        guidance = skills.select_chapter_guidance(
            title, skill=skill, section_key=getattr(chapter, 'section_key', None))
        if guidance is not None:
            return guidance['key'] == 'personnel'
    if re.search(r'后续.*服务|服务.*后续', title):
        return False
    return bool(re.search(r'拟投入.*人员|人员.*(?:配置|安排|投入|配备)', title))


def chapter_candidates(db: Session, user: User, project, chapter, *, skill=None) -> dict:
    """生成时只读查询同租户候选；历史项目相同也不自动承诺本次投入。"""
    if not requires_personnel_roster(chapter, skill=skill):
        return {'items': [], 'block_ids': [], 'person_ids': [], 'prompt': ''}
    from app.services.public_research import store_source
    from uuid import UUID
    # Filter before pagination: a matching project's roster must not be lost
    # among the first global profiles or silently shortened to twelve people.
    matched = query_for_ai(db, user, historical_project_name=project.name, limit=100)
    if matched['total'] > len(matched['items']):
        raise err('PERSONNEL_CONTEXT_TOO_LARGE', '本项目历史人员超过单次输入上限，请分批核对，不能以截断名单生成。', 422)
    rows = matched['items'] or query_for_ai(db, user, limit=100)['items']
    rows.sort(key=lambda p: (not any(a['project_name'] == project.name for a in p['assignments']),
                             not p['usable_for_assignment'], p['name'], p['id']))
    candidates = rows if matched['total'] else rows[:12]
    block_ids = []
    lines = ['【人员库只读查询结果】',
             '以下为有来源的候选人员，不是本项目已确认投入名单。仅verified且available可列拟配候选，仍需项目岗位确认；其他人员只能列内部待确认问题。',
             '不得自行推算年龄、现时从业年限或证书有效期。历史岗位不等于本次任职。',
             '同名不同档案不按姓名自动合并，须核对来源和身份；历史项目匹配只用于查询，不改变核实或投入状态。']
    for person in candidates:
        profile = {key: person[key] for key in ('id', 'name', 'education', 'title', 'specialties',
                    'certificates', 'availability', 'verification_status', 'usable_for_assignment',
                    'attributes', 'sources', 'assignments', 'cautions')}
        profile['attributes'] = {key: value for key, value in profile['attributes'].items()
                                 if key not in ('image_evidence', 'attribute_evidence')}
        profile['sources'] = profile['sources'][:6]
        if matched['total']:
            # Other historical assignments remain in the library, not this
            # project's model context where they can be mistaken for its roles.
            profile['assignments'] = [a for a in profile['assignments'] if a['project_name'] == project.name]
        text = json.dumps(profile, ensure_ascii=False, default=str)
        # 用户已授权从方案导入并供项目AI查询；保留来源与状态，敏感字段已清理。
        ids = store_source(db, project, title=f"人员库候选：{person['name']}·{person['id']}",
                           text=text, classification='redacted_allowed', role='corporate')
        block_ids.extend(ids)
        lines.append(f"人员 {person['name']} | evidence={','.join(ids)} | " + text[:5000])
    return {'items': candidates, 'block_ids': block_ids, 'person_ids': [p['id'] for p in candidates],
            'prompt': '\n'.join(lines) if candidates else '【人员库】没有可查询的有来源人员，不能编造人员名单。'}


def _string_value(value):
    if isinstance(value, dict):
        return value.get('value') or value.get('text')
    return value


def _list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def import_reference_people(db: Session, user: User, payload: dict, *, commit=True) -> dict:
    """每条来源记录幂等；仅显式强身份键允许跨来源归并，绝不只凭姓名合并。"""
    require_manager(db, user)
    rows = payload.get('people') or payload.get('persons') or []
    if not isinstance(rows, list):
        raise err('PERSONNEL_IMPORT_INVALID', 'people必须为数组', 422)
    sources = payload.get('sources') or []
    source_map = {str(s.get('source_id') or s.get('id') or s.get('document_id')): s
                  for s in sources if isinstance(s, dict)}
    report = {'created': 0, 'merged': 0, 'skipped': 0, 'issues': [], 'person_ids': []}
    for index, raw in enumerate(rows):
        if not isinstance(raw, dict) or not str(raw.get('name') or '').strip():
            report['issues'].append({'row': index, 'code': 'NAME_MISSING'})
            continue
        attrs = raw.get('attributes') or {}
        if isinstance(attrs, list):
            attrs = {str(x.get('name') or x.get('field')): x.get('value') for x in attrs if isinstance(x, dict)}
        if not isinstance(attrs, dict):
            attrs = {}
        refs = clean_private(_list(raw.get('source_refs') or raw.get('sources')))
        # 将来源文件元数据附于定位记录，避免来源表丢失后不能复核。
        for ref in refs:
            if isinstance(ref, dict):
                source = source_map.get(str(ref.get('source_id') or ref.get('document_id')))
                if source:
                    for key in ('sha256', 'filename', 'file_path', 'project_name'):
                        if not ref.get(key) and source.get(key):
                            ref[key] = source[key]
        locations = [{key: ref.get(key) for key in ('sha256', 'table_index', 'row_index', 'paragraph_index')
                      if ref.get(key) is not None} for ref in refs if isinstance(ref, dict)]
        if not locations or not any(loc.get('sha256') for loc in locations):
            report['issues'].append({'row': index, 'code': 'SOURCE_HASH_MISSING'})
            continue
        token = digest([raw['name'].strip(), sorted(locations, key=lambda x: json.dumps(x, sort_keys=True))])
        # Secondary replay keys live inside sanitized JSON. Break digit runs so a
        # legitimate digest cannot be mistaken for a phone/identity number.
        source_token = '-'.join(token[offset:offset+8] for offset in range(0,len(token),8))
        existing = db.query(ExpertPerson).filter(ExpertPerson.tenant_id == user.tenant_id, ExpertPerson.import_key == token).first()
        if existing is None:
            # 额外来源归并时也能辨认同一次输入；来源里不保存人物姓名用于身份匹配。
            for candidate in db.query(ExpertPerson).filter(ExpertPerson.tenant_id == user.tenant_id).all():
                if any(isinstance(ref, dict) and ref.get('import_record_key') in (token,source_token) for ref in candidate.sources or []):
                    existing = candidate
                    break
        if existing:
            report['skipped'] += 1
            report['person_ids'].append(str(existing.id))
            continue
        identity = raw.get('identity_key')
        identity_hash = digest(identity) if identity and str(identity).strip() != raw['name'].strip() else None
        person = db.query(ExpertPerson).filter(ExpertPerson.tenant_id == user.tenant_id,
            ExpertPerson.identity_hash == identity_hash).first() if identity_hash else None
        profile = {'name': raw['name'].strip(), 'availability': 'unknown', 'verification_status': 'candidate'}
        for field in ('organization', 'education', 'title', 'experience_years', 'experience_text'):
            value = _string_value(raw.get(field, attrs.get(field)))
            if value is not None:
                profile[field] = value
        for field in ('specialties', 'skills'):
            profile[field] = _list(_string_value(raw.get(field, attrs.get(field))))
        profile['certificates'] = _list(raw.get('certificates') or raw.get('qualifications') or attrs.get('certificates'))
        # 年龄、毕业与从业等资料时点信息原样保留，不按当前年份推算或改写。
        profile['attributes'] = {**attrs, **{key: raw[key] for key in
            ('project_experience', 'attribute_evidence', 'image_evidence') if raw.get(key)}}
        if any(key in attrs for key in ('age', 'experience_years', 'working_years', 'design_years',
                                       'age_at_reference_years', 'survey_design_experience_years')):
            profile['attributes'] = {**profile['attributes'], 'as_of': raw.get('as_of') or attrs.get('as_of'),
                'time_basis_note': '来源方案当时的值；as_of为空表示时点待核实，不代表当前值'}
        profile['sources'] = [{**ref, 'import_record_key': source_token} if isinstance(ref, dict) else ref for ref in refs]
        profile = clean_private(profile)
        _validate_profile(profile)
        assignments = raw.get('historical_assignments') or raw.get('assignments') or []
        if person is None:
            person = create_person(db, user, {**profile, 'assignments': assignments}, commit=False)
            person.import_key, person.identity_hash = token, identity_hash
            report['created'] += 1
        else:
            conflicts = list(person.conflicts or [])
            for field in ('name', 'organization', 'education', 'title', 'experience_years', 'experience_text'):
                new_value = profile.get(field)
                old_value = getattr(person, field)
                if new_value and old_value and new_value != old_value:
                    conflicts.append({'field': field, 'existing': old_value, 'incoming': new_value, 'source_refs': refs})
                elif new_value and not old_value:
                    setattr(person, field, new_value)
            for field in LIST_FIELDS:
                combined = list(getattr(person, field) or [])
                for item in profile.get(field) or []:
                    if item not in combined:
                        combined.append(item)
                setattr(person, field, combined)
            combined_attrs = dict(person.attributes or {})
            for key, value in profile.get('attributes', {}).items():
                if key not in combined_attrs:
                    combined_attrs[key] = value
                elif combined_attrs[key] != value:
                    conflicts.append({'field': 'attributes.' + key, 'existing': combined_attrs[key],
                                      'incoming': value, 'source_refs': refs})
            person.attributes = combined_attrs
            person.conflicts = conflicts
            if conflicts:
                person.verification_status = 'disputed'
            person.row_version += 1
            _append_assignments(db, user, person, assignments)
            report['merged'] += 1
        db.flush()
        report['person_ids'].append(str(person.id))
    audit.record(db, user, 'personnel.import', 'expert_person', None,
        {key: value for key, value in report.items() if key != 'person_ids'})
    if commit:
        db.commit()
    return report
