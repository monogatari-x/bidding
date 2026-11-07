"""Download a real product export and isolate one chapter without rebuilding it."""
from pathlib import Path
import argparse
import hashlib
import json
from urllib.request import Request, urlopen
from zipfile import ZipFile
from copy import deepcopy
from lxml import etree


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--project', required=True)
    ap.add_argument('--title', required=True)
    ap.add_argument('--output', required=True)
    args = ap.parse_args()
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=False)
    base = 'http://127.0.0.1:8901'
    req = Request(base + '/api/v1/projects/' + args.project + '/exports',
                  data=b'{"mode":"review_draft"}',
                  headers={'X-POC-User': 'alice', 'Content-Type': 'application/json'})
    with urlopen(req, timeout=180) as response:
        job = json.load(response)
    (out / 'export-job.json').write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding='utf-8')
    with urlopen(Request(base + job['download_url'], headers={'X-POC-User': 'alice'}), timeout=180) as response:
        raw = response.read()
    assert hashlib.sha256(raw).hexdigest() == job['sha256']
    product = out / 'product-export.docx'
    product.write_bytes(raw)
    ns = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    with ZipFile(product) as source:
        root = etree.fromstring(source.read('word/document.xml'))
        body = root.find('w:body', ns)
        selected, active = [], False
        for item in body:
            text = ''.join(item.xpath('.//w:t/text()', namespaces=ns))
            style = item.xpath('./w:pPr/w:pStyle/@w:val', namespaces=ns)
            heading = bool(style and style[0] == 'Heading1')
            if heading and args.title in text:
                active = True
            elif active and (heading or text == '本章待确认事项'):
                break
            if active:
                selected.append(deepcopy(item))
        assert selected, 'Chapter heading not found'
        sect = body.find('w:sectPr', ns)
        for item in list(body):
            body.remove(item)
        for item in selected:
            body.append(item)
        if sect is not None:
            body.append(sect)
        with ZipFile(out / 'chapter.docx', 'w') as target:
            for item in source.infolist():
                target.writestr(item, etree.tostring(root, xml_declaration=True, encoding='UTF-8', standalone=True)
                                if item.filename == 'word/document.xml' else source.read(item.filename))
    print(json.dumps({'export_id': job['id'], 'sha256': job['sha256'], 'body_elements': len(selected),
                      'output': str(out)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
