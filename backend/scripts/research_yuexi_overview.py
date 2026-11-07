import sys, json, hashlib
from pathlib import Path
from uuid import UUID
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from docx import Document as WordDocument
from app.db import SessionLocal
from app.models import Project, Chapter, User
from app.services.public_research import research_region, store_source
from app.services.chapter_generation import generate_chapter


def main():
    output = Path('var/quality/yuexi-overview')
    output.mkdir(parents=True, exist_ok=True)
    reference = Path('../docs/data/中标项目参考/2026.01.14 A1 河南+四川省越西河越西县段防洪治理工程/勘察设计方案.docx')
    doc = WordDocument(reference)
    excerpt = '\n'.join(f'正文P{i}: {doc.paragraphs[i].text}' for i in range(200,275))
    excerpt = '用户授权的本项目实际使用方案，原文件SHA256='+hashlib.sha256(reference.read_bytes()).hexdigest()+'\n正文段落号从零开始，不是页码。资料年份以原文为准，区域数据可能有口径冲突，不当作现时工程区实测值。\n'+excerpt
    research_file = output/'research.json'
    if research_file.exists():
        research = json.loads(research_file.read_text(encoding='utf-8'))
    else:
        print('RESEARCH START', flush=True)
        research = research_region('四川省凉山州越西县', as_of='2026-01-14', max_rounds=5)
        research_file.write_text(json.dumps(research, ensure_ascii=False, indent=2), encoding='utf-8')
        print('RESEARCH DONE', len(research['pages']), flush=True)
    with SessionLocal() as db:
        project = db.get(Project, UUID('8e4b86dc-af19-460d-af71-a2fa41c3d371'))
        user = db.query(User).filter(User.account=='alice').one()
        store_source(db, project, title='授权参考：越西河实际使用方案工程概况·正文P200至P274',
                     text=excerpt, classification='redacted_allowed', role='reference')
        for page in research['pages']:
            # 搜索/读取属于候选资料；不把发布于编制时点之后的页面自动认作当时事实。
            text = f"公开网页候选资料，需核对发布时间与统计年份。URL={page['url']}\n标题={page['title']}\n获取时间={page['fetched_at']}\n"+page['text']
            store_source(db, project, title=('公开检索：'+page['title'][:100]+' '+page['url'])[:300], text=text)
        db.commit()
        chapter = db.get(Chapter, UUID('91d4ff88-f6c4-453e-bb19-cb604c83932a'))
        if not chapter or chapter.archived or chapter.project_id != project.id:
            raise RuntimeError('用户指定章节不可用，拒绝改写其他章节')
        print('GENERATE', chapter.title, flush=True)
        result = generate_chapter(db,user,chapter,instruction='依据当前招标和本项目实际使用方案的工程概况逐小节写实。先区域背景，下设位置境域、地形地貌、气候、水文、资源、社会经济三级小节，再工程概况、现状、建设必要性。资料时点为2026年1月14日前；公开网页只作背景核实，未来数据不用。实际稿同口径数值有矛盾时不选其中之一硬写。不要写岗位安排、校审制度、工期承诺或方法方案凑数。对区域资料有据展开；不得编造踏勘、灾损或计算结果。')
        (output/'generated.json').write_text(json.dumps(result,ensure_ascii=False,default=str,indent=2),encoding='utf-8')
        print('DONE', result['revision']['revision'], flush=True)


if __name__=='__main__':
    main()
