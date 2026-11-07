"""PDF page inventory for D52; this is not a claim of visual page acceptance."""
from pathlib import Path
import json
import re
import argparse
from pypdf import PdfReader

parser = argparse.ArgumentParser(); parser.add_argument('--tag', default='export-1556-final')
args = parser.parse_args()
assert args.tag.startswith('export-') and args.tag.replace('-', '').isalnum()
root = Path(__file__).resolve().parents[1] / 'var/quality/s2-implementation-2026-10-29/d53-review' / args.tag
target = root / 'page-audit.json'
assert not target.exists()
reader = PdfReader(root / 'rendered/product-export.pdf')
pages = []
for i, page in enumerate(reader.pages, 1):
    value = page.extract_text() or ''
    matches = list(re.finditer(r'第\s*(\d+)\s*章', value))
    chapters = sorted({int(m.group(1)) for m in matches}) if i > 9 else []
    pages.append({'page': i, 'text_length': len(value.strip()), 'chapter_numbers': chapters,
                  'paragraph_anchor': '非页码' in value,
                  'text': value})
starts = {}
for p in pages:
    for n in p['chapter_numbers']: starts.setdefault(str(n), p['page'])
record = {'page_count': len(pages), 'chapter_starts': starts,
          'low_text_pages': [{'page': p['page'], 'length': p['text_length']} for p in pages if p['text_length'] < 50],
          'pages': pages, 'human_visual_review': False}
target.write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
print(json.dumps({k: record[k] for k in ('page_count', 'chapter_starts', 'low_text_pages')}, ensure_ascii=False))
