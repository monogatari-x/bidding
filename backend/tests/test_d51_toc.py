"""A reader without field refresh must receive usable navigation, not instructions."""
from io import BytesIO
from docx import Document
from docx.oxml.ns import qn
from app.services.docx_export import _render_toc, ensure_template, _clear_body
from app.services.docx_toc import populate


def test_toc_cache_round_trip_contains_real_headings_and_resolvable_links():
    doc=Document(str(ensure_template())); _clear_body(doc); _render_toc(doc)
    doc.add_paragraph('第1章 工程概况',style='Heading 1')
    doc.add_paragraph('区域背景',style='Heading 2')
    doc.add_paragraph('正常正文，不能复制进目录。')
    manifest=populate(doc)
    assert manifest==dict(entries=2,navigation_cached=True,page_numbers_cached=False)
    stream=BytesIO(); doc.save(stream); stream.seek(0)
    loaded=Document(stream)
    links=list(loaded.element.iter(qn('w:hyperlink')))
    bookmarks={e.get(qn('w:name')) for e in loaded.element.iter(qn('w:bookmarkStart'))}
    assert len(links)==2 and all(e.get(qn('w:anchor')) in bookmarks for e in links)
    assert [''.join(e.itertext()) for e in links]  # Actual cached text survives save/load.
    xml=loaded.element.xml
    assert '更新域' not in xml and '右键' not in xml
    nodes=list(loaded.element.iter())
    begins=[e for e in nodes if e.tag==qn('w:fldChar') and e.get(qn('w:fldCharType'))=='begin']
    ends=[e for e in nodes if e.tag==qn('w:fldChar') and e.get(qn('w:fldCharType'))=='end']
    assert len(begins)==len(ends)==1
    assert nodes.index(begins[0])<nodes.index(links[0])<nodes.index(links[-1])<nodes.index(ends[0])


def test_no_toc_does_not_mutate_an_existing_document():
    doc=Document(); doc.add_paragraph('原有正文。'); before=doc.element.xml
    assert populate(doc)['navigation_cached'] is False
    assert doc.element.xml==before
