"""Read-only PDF text/page index for visual QA; does not claim human page review."""
from pathlib import Path
import json
import re
import argparse
from pypdf import PdfReader

parser=argparse.ArgumentParser(); parser.add_argument('--tag',default='export-fixed-baseline'); args=parser.parse_args()
assert args.tag.startswith('export-') and all(c.isalnum() or c == '-' for c in args.tag)
out=Path(__file__).resolve().parents[1]/'var/quality/s2-implementation-2026-10-29/d51-review'/args.tag
pdf=PdfReader(out/'rendered/product-export.pdf')
pages=[]
for index,page in enumerate(pdf.pages,1):
    lines={}
    def visit(value,cm,tm,font,size):
        if size>=15.5 and value.strip():
            y=round(tm[5]/2)*2
            lines.setdefault(y,[]).append((tm[4],value.strip()))
    text=page.extract_text(visitor_text=visit)
    heads=[''.join(t for _,t in sorted(spans)) for _,spans in sorted(lines.items(),reverse=True)]
    compact=re.sub(r'\s|\ufeff','',text)
    pages.append({'page':index,'headings':heads,'text_length':len(text.strip()),
        'bad_paragraph_as_page':bool(re.search(r'第(?:2690|2601)页',compact)),
        'anchor':any(word in compact for word in ('原文段落2690之后','原文段落2601之后'))})
record={'page_count':len(pages),'low_text_pages':[p for p in pages if p['text_length']<65],
        'bad_anchor_pages':[p['page'] for p in pages if p['bad_paragraph_as_page']],
        'anchor_pages':[p['page'] for p in pages if p['anchor']],
        'headings':[p for p in pages if p['headings']], 'human_visual_review':False}
(out/'page-audit.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
print(json.dumps(record,ensure_ascii=False,indent=2))
