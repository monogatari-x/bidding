"""机构共享专家人员库，AI查询只读。"""
from uuid import UUID
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app.models import User
from app.services import personnel

router = APIRouter(tags=['personnel'])


class PersonnelWrite(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=100)
    organization: str | None = Field(default=None, max_length=300)
    specialties: list[str] = Field(default_factory=list, max_length=100)
    education: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    certificates: list[dict] = Field(default_factory=list, max_length=100)
    experience_years: int | None = Field(default=None, ge=0, le=100)
    experience_text: str | None = None
    skills: list[str] = Field(default_factory=list, max_length=100)
    attributes: dict = Field(default_factory=dict)
    sources: list[dict] = Field(default_factory=list, max_length=500)
    assignments: list[dict] = Field(default_factory=list, max_length=300)
    verification_status: Literal['candidate', 'verified', 'disputed'] = 'candidate'
    availability: Literal['unknown', 'available', 'unavailable'] = 'unknown'
    availability_note: str | None = None
    notes: str | None = None


class PersonnelPatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    row_version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=100)
    organization: str | None = Field(default=None, max_length=300)
    specialties: list[str] | None = None
    education: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    certificates: list[dict] | None = None
    experience_years: int | None = Field(default=None, ge=0, le=100)
    experience_text: str | None = None
    skills: list[str] | None = None
    attributes: dict | None = None
    sources: list[dict] | None = None
    verification_status: Literal['candidate', 'verified', 'disputed'] | None = None
    availability: Literal['unknown', 'available', 'unavailable'] | None = None
    availability_note: str | None = None
    notes: str | None = None


class PersonnelQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    q: str | None = Field(default=None, max_length=200)
    specialty: str | None = Field(default=None, max_length=100)
    role: str | None = Field(default=None, max_length=100)
    title: str | None = Field(default=None, max_length=100)
    availability: Literal['unknown', 'available', 'unavailable'] | None = None
    verification_status: Literal['candidate', 'verified', 'disputed'] | None = None
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


@router.get('/personnel', response_model=None)
def list_people(q: str | None = Query(None, max_length=200), specialty: str | None = None,
    role: str | None = None, title: str | None = None,
    availability: Literal['unknown', 'available', 'unavailable'] | None = None,
    verification_status: Literal['candidate', 'verified', 'disputed'] | None = None,
    limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return personnel.list_people(db, user, q=q, specialty=specialty, role=role, title=title,
        availability=availability, verification_status=verification_status, limit=limit, offset=offset)


@router.post('/personnel:query', response_model=None)
def query_people(body: PersonnelQuery, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return personnel.query_for_ai(db, user, **body.model_dump(exclude_none=True))


@router.post('/personnel', response_model=None, status_code=201)
def create_person(body: PersonnelWrite, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = personnel.create_person(db, user, body.model_dump())
    return personnel.serialize_person(db, row, manager=True)


@router.get('/personnel/{person_id}', response_model=None)
def get_person(person_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return personnel.serialize_person(db, personnel.get_person(db, user, person_id), manager=personnel.can_manage(db, user))


@router.patch('/personnel/{person_id}', response_model=None)
def patch_person(person_id: UUID, body: PersonnelPatch, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    data = body.model_dump(exclude_unset=True)
    for field in ('name', 'availability', 'verification_status', 'specialties', 'certificates', 'skills', 'sources', 'attributes'):
        if field in data and data[field] is None:
            from app.errors import err
            raise err('PERSONNEL_FIELD_INVALID', f'{field}不可设为空值', 422)
    row = personnel.update_person(db, user, person_id, data)
    return personnel.serialize_person(db, row, manager=True)
