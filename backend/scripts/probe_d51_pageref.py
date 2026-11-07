"""Prototype real page-reference fields on a disposable export copy."""
from pathlib import Path
import subprocess
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from pypdf import PdfReader

base=Path(__file__).resolve().parents[1]/'var/quality/s2-implementation-2026-10-29/d51-review'
out=base/'export-pageref-probe';out.mkdir(exist_ok=False)
doc=Document(base/'export-toc-validated/product-export.docx')
width=doc.sections[0].page_width.twips-doc.sections[0].left_margin.twips-doc.sections[0].right_margin.twips
count=0
for p in doc.element.iter(qn('w:p')):
    links=[n for n in p.findall(qn('w:hyperlink')) if (n.get(qn('w:anchor')) or '').startswith('bidtoc_')]
    if not links:continue
    props=p.find(qn('w:pPr'));tabs=OxmlElement('w:tabs');tab=OxmlElement('w:tab')
    tab.set(qn('w:val'),'right');tab.set(qn('w:leader'),'dot');tab.set(qn('w:pos'),str(width))
    tabs.append(tab);props.append(tabs)
    run=OxmlElement('w:r');run.append(OxmlElement('w:tab'))
    pos=p.index(links[-1])+1;p.insert(pos,run)
    field=OxmlElement('w:fldSimple');field.set(qn('w:instr'),' PAGEREF '+links[-1].get(qn('w:anchor'))+' \\h ')
    field.set(qn('w:dirty'),'true');r=OxmlElement('w:r');t=OxmlElement('w:t');t.text=' ';r.append(t);field.append(r)
    p.insert(pos+1,field);count+=1
doc.save(out/'product-export.docx')
profile=(out/'lo-profile').resolve().as_uri()
lo=Path('D:/Glow/Projects/Temp/bidding-poc/tools/libreoffice-26.8.2/extracted/program/soffice.exe')
result=subprocess.run([str(lo),'-env:UserInstallation='+profile,'--headless','--convert-to','pdf','--outdir',str(out),str(out/'product-export.docx')],capture_output=True,text=True,timeout=60)
print('PAGEREF_FIELDS',count,'LO_EXIT',result.returncode,result.stdout,result.stderr)
pdf=PdfReader(out/'product-export.pdf')
(out/'toc-p2.txt').write_text(pdf.pages[1].extract_text(),'utf-8')
print(pdf.pages[1].extract_text())
