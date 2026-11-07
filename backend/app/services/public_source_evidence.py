"""公开来源状态按内容版本生效，所有证据入口共享此过滤条件。"""
from uuid import UUID

from sqlalchemy import and_, exists, or_, select

from app.models import Chapter, ChapterRevision, Document, DocumentVersion, PublicSource, PublicSourceEvidence, SourceBlock

PROJECT_NEWS_WORDS = ('激战', '开工', '施工进展', '竣工', '建设现场', '中标', '招标公告', '推进会')


def is_project_news(title):
    return '工程' in title and any(word in title for word in PROJECT_NEWS_WORDS)


def usable_condition(as_of=None):
    from datetime import date
    linked = exists(select(PublicSourceEvidence.id).join(
        PublicSource, PublicSource.id == PublicSourceEvidence.source_id
    ).where(
        PublicSourceEvidence.block_id == SourceBlock.id,
        PublicSourceEvidence.content_sha256 == PublicSource.content_sha256,
        PublicSource.project_id == Document.project_id,
        PublicSource.tenant_id == Document.tenant_id,
        PublicSource.status != 'rejected',
        ~and_(PublicSource.title.contains('工程'), or_(*[PublicSource.title.contains(w) for w in PROJECT_NEWS_WORDS])),
        PublicSource.published_date.is_not(None),
        PublicSource.published_date <= (as_of or date.today().isoformat()),
    ))
    # 历史未建立内容版本关联的联网文档不自动当作可用来源；需重新取证。
    return or_(~Document.title.like('公开检索：%'), linked)


def register_blocks(db, source, block_ids):
    blocks = (db.query(SourceBlock).join(DocumentVersion, DocumentVersion.id == SourceBlock.document_version_id)
              .join(Document, Document.id == DocumentVersion.document_id)
              .filter(SourceBlock.id.in_([UUID(str(x)) for x in block_ids]),
                      Document.project_id == source.project_id, Document.tenant_id == source.tenant_id).all())
    if len(blocks) != len(set(block_ids)):
        raise ValueError('公开来源证据不属于同一项目')
    for block in blocks:
        if not db.query(PublicSourceEvidence).filter_by(source_id=source.id, block_id=block.id,
                                                       content_sha256=source.content_sha256).first():
            db.add(PublicSourceEvidence(source_id=source.id, block_id=block.id,
                                        content_sha256=source.content_sha256))
    db.flush()


def invalidate_revisions(db, source):
    ids = {str(row[0]) for row in db.query(PublicSourceEvidence.block_id).filter_by(source_id=source.id).all()}
    rows = (db.query(ChapterRevision).join(Chapter, Chapter.id == ChapterRevision.chapter_id)
            .filter(Chapter.project_id == source.project_id, Chapter.tenant_id == source.tenant_id).all())
    for revision in rows:
        snapshot = revision.input_snapshot or {}
        used = ids.intersection(str(x) for x in snapshot.get('source_block_ids', []))
        cited = any(str(item.get('id')) == str(source.id) and item.get('cited')
                    for item in (revision.content_json or {}).get('public_sources', []))
        if used or cited:
            revision.needs_recheck = True
            revision.source_state = 'needs_check'
            if revision.status == 'approved':
                revision.status = 'needs_review'
