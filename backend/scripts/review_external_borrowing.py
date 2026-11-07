"""外部借鉴复核：只执行已检查的纯函数/内存DOCX探针，不接入或运行外部服务。"""
import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess
import html
from xml.etree import ElementTree as ET

from docx import Document
from docx.enum.section import WD_SECTION
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from docx.table import Table

BASE = Path('D:/Glow/Projects/Temp/bidding-poc/github-analysis')
OUT = Path('var/quality/external-review-2026-10-29')
OUT.mkdir(parents=True, exist_ok=True)


def pure_functions(path, names, environment):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    definitions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert {n.name for n in definitions} == set(names)
    exec(compile(ast.Module(body=definitions, type_ignores=[]), str(path), 'exec'), environment)
    return environment


flow_path = BASE/'ai_bid/export/flowchart_renderer.py'
flow = pure_functions(flow_path, ['parse_flowchart_payload','parse_mermaid_flowchart','_wrap_text','build_flowchart_svg'],
                      {'html': html, 'json': json, 're': re})
chain = flow['parse_mermaid_flowchart']('flowchart TD\nA[开始] --> B[复核] --> C[提交]')
label = '详细说明'*10 + '最后的验收条件'
svg = flow['build_flowchart_svg'](flow['parse_flowchart_payload']({'nodes': [{'id':'A','text':label}]}))
parallel = flow['parse_flowchart_payload']({'nodes':['项目负责人','水文专业','测量专业']})
multi = flow['build_flowchart_svg'](flow['parse_flowchart_payload']({'nodes':[f'节点{i}' for i in range(12)]}))
flow_result = {'chain_expected_nodes': 3, 'chain_actual_nodes': len(chain['nodes']),
    'chain_actual_edges': len(chain['edges']), 'long_label_tail_preserved': '最后的验收条件' in svg,
    'edges_inferred_without_input': parallel['edges'], 'twelve_nodes_svg_width': ET.fromstring(multi).get('width'),
    'blank_input_nodes': flow['parse_flowchart_payload']({})['nodes']}

template_path = BASE/'dangwenxiang_bid-writer/scripts/fill_template.py'
tpl = pure_functions(template_path, ['heading_level','walk_sections','content_sections','_xml'],
                      {'re':re,'qn':qn,'Paragraph':Paragraph,'Table':Table})
doc = Document()
doc.add_heading('技术方案', level=1)
doc.add_paragraph('原模板正文')
doc.add_section(WD_SECTION.NEW_PAGE)
doc.add_heading('人员配置', level=1)
doc.add_paragraph('模板原有人名')
before = len(doc.element.xpath('.//w:sectPr'))
sections = tpl['walk_sections'](doc)
for element in sections[0][2]:
    node = tpl['_xml'](element)
    node.getparent().remove(node)
after = len(doc.element.xpath('.//w:sectPr'))
parsed = tpl['content_sections']([('h1','技术方案'),('h4','专项'),('h5','水文'),('p','正文')])
template_result = {'section_properties_before': before, 'after_first_section_replacement': after,
    'h5_heading_preserved': '水文' in json.dumps(parsed, ensure_ascii=False),
    'heading_alignment_checks_text': False,
    'note': '仅内存OOXML结构探针；不把此结果当成Word/PDF视觉验收'}

repos = []
for repo in sorted(BASE.iterdir()):
    if not repo.is_dir() or not (repo/'.git').exists():
        continue
    sha = subprocess.run(['git','-C',str(repo),'rev-parse','HEAD'], capture_output=True, text=True, check=True).stdout.strip()
    licenses = []
    for path in list(repo.glob('LICENSE*')) + list(repo.glob('NOTICE*')):
        if path.is_file():
            licenses.append({'name':path.name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
    repos.append({'repo':repo.name,'commit':sha,'license_files':licenses})

mapping = json.loads(Path('skills/water_design_v1/river_methods_sources.json').read_text(encoding='utf-8'))
sources = []
for item in mapping.get('external_sources', []):
    path = Path(item['origin'])
    sources.append({'id':item['id'], 'file_exists':path.is_file(),
                    'sha_matches':path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == item['sha256'],
                    'license_exists':(path.parent.parent/'LICENSE').is_file()})

result = {'flowchart_probes': flow_result, 'template_probes': template_result, 'repositories': repos,
          'd21_source_hashes':sources, 'inspected_file_hashes':{
              str(path):hashlib.sha256(path.read_bytes()).hexdigest() for path in (flow_path, template_path)}}
(OUT/'external-probes.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in result.items() if k not in ('repositories','inspected_file_hashes')},ensure_ascii=False,indent=2))
print('repositories_pinned',len(repos))
