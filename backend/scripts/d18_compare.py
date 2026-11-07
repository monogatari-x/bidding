"""按当前项目模型对比核心稿和正式参考方案，结果为辅助审查。"""
import sys
import json
from pathlib import Path
from uuid import UUID
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Project, Chapter, ChapterRevision, SourceBlock, Document, DocumentVersion
from app.services.chapter_generation import _call_json
from app.llm import AnthropicCompatClient

SAMPLES = [
    ('52e51056-f87e-4f83-9264-a95379f6e7a5', '2025.11.13'),
    ('8e4b86dc-af19-460d-af71-a2fa41c3d371', '2026.01.14'),
    ('9661102b-a1a5-46af-832c-80aeb1963d61', '河南+招标文件+米易'),
]


def main():
    root = Path('var/quality')
    for project_id, prefix in SAMPLES:
        with SessionLocal() as db:
            project = db.get(Project, UUID(project_id))
            chapter = db.query(Chapter).filter(Chapter.project_id == project.id, Chapter.level == 1,
                Chapter.archived.is_(False), Chapter.title.in_(['勘察设计方案', '勘察设计说明和勘察设计方案'])).one()
            revision = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter.id).order_by(ChapterRevision.revision.desc()).first()
            current = revision.content_json
            tender = db.query(SourceBlock.text).join(DocumentVersion, SourceBlock.document_version_id == DocumentVersion.id).join(Document, DocumentVersion.document_id == Document.id).filter(Document.project_id == project.id, Document.role == 'tender').all()
            tender_text = '\n'.join(row[0] or '' for row in tender)
            reference = next(root.glob(prefix + '*.txt')).read_text(encoding='utf-8')
            # 保留实际稿的专业方法片段；不将历史人员及项目数据当作当前资源。
            excerpts = []
            for word in ['控制测量', '勘察工作方案', '水文分析', '水面线', '冲刷', '坝型', '调洪', '渗流', '进度', '拟投入']:
                pos = reference.find(word, len(reference)//5)
                if pos >= 0:
                    excerpts.append(reference[max(0,pos-80):pos+1800])
            prompt = json.dumps({'project': project.name, 'revision': revision.revision,
                'tender_excerpt': tender_text[:20000], 'reference_method_excerpts': excerpts,
                'generated_core': current}, ensure_ascii=False)
            system = ('你是水利勘察设计投标方案审查员。对照当前招标摘录与实际使用方案的方法片段审查新核心稿。'
                      '历史稿仅供结构方法对照，不能移植事实、人员、标准或扩大合同范围。'
                      '只返回JSON：{"findings":[{"severity":"major|minor","section":"...","evidence":"新稿中的原句或缺项位置","gap":"具体差距","action":"可执行改法"}],"usable_parts":[],"limits":[]}。'
                      '最多8条实质问题，区分未提供的资料和真实漏项；不因篇幅较短判不合格，不生成设计结论或评分。')
            print('REVIEW', project.name, flush=True)
            result, usage = _call_json(AnthropicCompatClient(), system, prompt,
                lambda value: None if isinstance(value.get('findings'), list) else (_ for _ in ()).throw(ValueError('findings required')),
                max_tokens=5000, purpose='reference-comparison')
            (root / (project_id + '-comparison.json')).write_text(json.dumps({'project': project.name,
                'chapter_revision': revision.revision, 'review': result, 'usage': usage,
                'scope': '核心章+招标前段摘录+正式参考方法片段；模型辅助审查'}, ensure_ascii=False, indent=2), encoding='utf-8')
            print('DONE', project.name, flush=True)


if __name__ == '__main__':
    main()
