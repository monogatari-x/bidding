"""Read-only OOXML extraction with stable paragraph/table/image anchors (no model calls)."""
from pathlib import Path
import hashlib
import json
import re
from zipfile import ZipFile
import xml.etree.ElementTree as E

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'backend/var/quality/s2-implementation-2026-10-29'
NS = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
      'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
      'v': 'urn:schemas-microsoft-com:vml',
      'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}


def extract():
    path = next((ROOT / 'docs/data/中标项目参考').glob('*四川省越西河*/勘察设计方案.docx'))
    with ZipFile(path) as z:
        styles = E.fromstring(z.read('word/styles.xml'))
        stylemap = {}
        for s in styles.findall('w:style', NS):
            name = s.find('w:name', NS)
            outline = s.find('w:pPr/w:outlineLvl', NS)
            stylemap[s.get('{%s}styleId' % NS['w'])] = {
                'name': name.get('{%s}val' % NS['w']) if name is not None else '',
                'outline': outline.get('{%s}val' % NS['w']) if outline is not None else None}
        body = E.fromstring(z.read('word/document.xml')).find('w:body', NS)
        items = []
        pno = tno = 0
        for el in body:
            if el.tag == '{%s}p' % NS['w']:
                pno += 1
                text = ''.join(t.text or '' for t in el.findall('.//w:t', NS)).strip()
                style = el.find('w:pPr/w:pStyle', NS)
                sid = style.get('{%s}val' % NS['w']) if style is not None else ''
                info = stylemap.get(sid, {})
                outline = el.find('w:pPr/w:outlineLvl', NS)
                level = outline.get('{%s}val' % NS['w']) if outline is not None else info.get('outline')
                imageids = [b.get('{%s}embed' % NS['r']) for b in el.findall('.//a:blip', NS)]
                vmlids = [b.get('{%s}id' % NS['r']) for b in el.findall('.//v:imagedata', NS)]
                objects = len(el.findall('.//w:object', NS))
                if text or imageids or vmlids or objects:
                    items.append({'anchor': f'p{pno:04}', 'kind': 'paragraph', 'text': text,
                                  'style_id': sid, 'style_name': info.get('name'),
                                  'outline': level, 'image_ids': imageids,
                                  'vml_image_ids': vmlids, 'embedded_objects': objects})
            elif el.tag == '{%s}tbl' % NS['w']:
                tno += 1
                rows = []
                for tr in el.findall('w:tr', NS):
                    rows.append(['\n'.join(''.join(t.text or '' for t in p.findall('.//w:t', NS))
                                           for p in tc.findall('.//w:p', NS)) for tc in tr.findall('w:tc', NS)])
                items.append({'anchor': f'tbl{tno:04}', 'kind': 'table', 'rows': rows})
        result = {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                  'paragraphs': pno, 'tables': tno, 'items': items,
                  'visual_review': 'not performed; legacy OLE/VML formulas require rendering, not inferred from empty XML text'}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/'reference-docx.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = []
    for item in items:
        text = item.get('text') or '\n'.join(' | '.join(row) for row in item.get('rows', []))
        visual = f" [drawing={item.get('image_ids', [])}; vml={item.get('vml_image_ids', [])}; OLE={item.get('embedded_objects', 0)}]" if any(item.get(k) for k in ('image_ids', 'vml_image_ids', 'embedded_objects')) else ''
        lines.append(f"[{item['anchor']}] {text}{visual}")
    (OUT/'reference-docx.txt').write_text('\n\n'.join(lines), encoding='utf-8')
    headings = [{'anchor': i['anchor'], 'level': i.get('outline'), 'text': i.get('text', '')}
                for i in items if i.get('outline') is not None]
    (OUT/'reference-outline.json').write_text(json.dumps(headings, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'paragraphs': pno, 'tables': tno, 'headings': len(headings),
                      'image_paragraphs': sum(bool(i.get('image_ids')) for i in items),
                      'vml_images': sum(len(i.get('vml_image_ids', [])) for i in items),
                      'embedded_objects': sum(i.get('embedded_objects', 0) for i in items)}, ensure_ascii=False))
    for i in headings:
        if i['level'] in ('0', '1'):
            print(i['anchor'], i['level'], i['text'])


if __name__ == '__main__':
    extract()
