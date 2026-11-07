"""Write a real, clickable TOC field cache without inventing pagination.

Word can replace this cache with its paginated TOC on field update. Other readers
still receive the actual heading list, rather than an empty instruction placeholder.
"""
from docx.oxml import OxmlElement
from docx.oxml.ns import qn


def populate(doc):
    paragraphs = list(doc.paragraphs)
    toc = next((p for p in paragraphs if any(
        (n.text or '').strip().startswith('TOC ') for n in p._p.iter(qn('w:instrText')))), None)
    if toc is None:
        return {'entries': 0, 'navigation_cached': False, 'page_numbers_cached': False}
    headings = [(p, int(p.style.name[-1])) for p in paragraphs
                if p.style and p.style.name in ('Heading 1', 'Heading 2', 'Heading 3') and p.text.strip()]
    ids=[int(n.get(qn('w:id'))) for n in doc.element.iter(qn('w:bookmarkStart'))
         if str(n.get(qn('w:id')) or '').isdigit()]
    next_id=max(ids, default=0)+1
    # Retain field begin/instruction/separator; replace only cached field result.
    separated=False
    for run in list(toc._p):
        if separated:
            toc._p.remove(run)
        else:
            # add_field may put the whole field in one run. Remove its old
            # result/end children too, so the new cache is inside the field.
            for node in list(run):
                if separated:
                    run.remove(node)
                elif node.tag==qn('w:fldChar') and node.get(qn('w:fldCharType'))=='separate':
                    separated=True
    parent=toc._p.getparent(); last=toc._p
    for index,(heading,level) in enumerate(headings):
        name=f'bidtoc_{next_id}'
        start=OxmlElement('w:bookmarkStart'); start.set(qn('w:id'),str(next_id)); start.set(qn('w:name'),name)
        end=OxmlElement('w:bookmarkEnd'); end.set(qn('w:id'),str(next_id)); next_id+=1
        heading._p.insert(1 if heading._p.pPr is not None else 0,start); heading._p.append(end)
        p=toc._p if index==0 else OxmlElement('w:p')
        if index:
            parent.insert(parent.index(last)+1,p)
        props=p.find(qn('w:pPr'))
        if props is None:
            props=OxmlElement('w:pPr'); p.insert(0,props)
        for old in list(props):
            if old.tag in (qn('w:jc'),qn('w:ind'),qn('w:spacing')):props.remove(old)
        align=OxmlElement('w:jc'); align.set(qn('w:val'),'left'); props.append(align)
        indent=OxmlElement('w:ind'); indent.set(qn('w:left'),str((level-1)*280)); indent.set(qn('w:firstLine'),'0'); props.append(indent)
        spacing=OxmlElement('w:spacing'); spacing.set(qn('w:after'),'60'); props.append(spacing)
        link=OxmlElement('w:hyperlink'); link.set(qn('w:anchor'),name); link.set(qn('w:history'),'1')
        run=OxmlElement('w:r'); text=OxmlElement('w:t'); text.text=heading.text; run.append(text); link.append(run); p.append(link)
        last=p
    end_run=OxmlElement('w:r'); field_end=OxmlElement('w:fldChar'); field_end.set(qn('w:fldCharType'),'end'); end_run.append(field_end); last.append(end_run)
    return {'entries':len(headings),'navigation_cached':True,'page_numbers_cached':False}
