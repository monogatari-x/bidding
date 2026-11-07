"""核对最终blocks，不把来源摘录/问题记录里的数字算作正文。"""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

OUT = Path('var/quality/s2-2026-10-29')
result = json.loads((OUT/'overview-generated.json').read_text(encoding='utf-8'))
r = result['revision']
c = r['content_json']


def block_text(b):
    return '\n'.join([b.get('text', ''), b.get('caption', ''), *b.get('items', []),
                      *b.get('headers', []), *[str(v) for row in b.get('rows', []) for v in row]])


text = '\n'.join(block_text(b) for b in c['blocks'])
snapshot = r['input_snapshot']
sources = c['public_sources']
headings = [(b.get('level'), b.get('text')) for b in c['blocks'] if b.get('type') == 'heading']
summary = {
    'revision': r['revision'], 'revision_id': r['id'], 'model': r['model'],
    'skill_versions': snapshot['skill_versions'], 'as_of': snapshot['as_of'],
    'body_chars': len(''.join(text.split())), 'body_sha256': hashlib.sha256(text.encode()).hexdigest(),
    'generic_phrase_count': text.count('按招标文件载明'),
    'broken_numeric_phrases': re.findall(r'(?:第|气温|降雨量|流长|面积|人口|海拔|相差|约)按招标文件载明', text),
    'headings': headings, 'four_main_sections': [h[1] for h in headings if h[0] == 2] ==
        ['区域背景', '工程概况', '工程区现状', '工程建设必要性'],
    'body_numbers_present': {k: k in text for k in ('2256.47','13.3','1113.2','14.07','13.1','25.30','0.562','24.29','1.01','818')},
    'public_source_count': len(sources), 'public_cited_count': sum(bool(s.get('cited')) for s in sources),
    'future_sources': [s['url'] for s in sources if s.get('published_date', '') > snapshot['as_of']],
    'sources': [{k: s.get(k) for k in ('id','org','title','url','stat_year','published_date','cited','status')}
                for s in sources],
    'numeric_repair': snapshot.get('numeric_repair'), 'research': snapshot.get('research'),
    'issue_counts': dict(Counter(i['code'] for i in r['issues'])),
    'unresolved_issues': [{k: i.get(k) for k in ('code','severity','block_id','status','message')}
                          for i in r['issues'] if i.get('status') not in ('verified',)],
    'open_question_count': len(r['open_questions']), 'status': r['status'], 'source_state': r['source_state'],
}
(OUT/f"overview-rev{r['revision']}-final.txt").write_text(text, encoding='utf-8')
(OUT/'overview-latest-audit.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({k: v for k, v in summary.items() if k not in ('sources','research','unresolved_issues')}, ensure_ascii=False, indent=2))
