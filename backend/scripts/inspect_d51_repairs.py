"""Read-only diff of professional targets, including exact protected table cells."""
from pathlib import Path
import argparse
import json

parser=argparse.ArgumentParser();parser.add_argument('run',type=Path)
parser.add_argument('--baseline',type=Path);parser.add_argument('--findings',type=Path);args=parser.parse_args()
meta=json.loads((args.run/'metadata.json').read_text('utf-8'));base=Path(meta['base_run'])
if args.baseline:base=args.baseline
findings=json.loads((args.findings or (args.run/'findings.json')).read_text('utf-8'));records=[]
protected={'chapter-7':{'b4':{(3,2)}},'chapter-10':{'b5':{(2,2),(2,3)}},'chapter-11':{'b9':{(6,2)}}}
violations=[]
for name,targets in findings.items():
    before=json.loads((base/name/'result.json').read_text('utf-8'))['revision']
    after=json.loads((args.run/name/'result.json').read_text('utf-8'))['revision']
    old={b['id']:b for b in before['blocks']};new={b['id']:b for b in after['blocks']}
    assert old.keys()==new.keys()
    assert all(old[k]==new[k] for k in old.keys()-targets.keys())
    for bid in targets:
        item={'chapter':name,'block':bid,'changed':old[bid]!=new[bid],'after':new[bid]}
        if bid in protected.get(name,{}):
            a,b=old[bid],new[bid];assert a['headers']==b['headers'] and a.get('caption')==b.get('caption')
            assert len(a['rows'])==len(b['rows'])
            diffs=[]
            for r,(x,y) in enumerate(zip(a['rows'],b['rows'])):
                assert len(x)==len(y)
                for c,(previous,current) in enumerate(zip(x,y)):
                    if previous!=current:diffs.append({'row':r,'col':c,'before':previous,'after':current})
            unexpected=[d for d in diffs if (d['row'],d['col']) not in protected[name][bid]]
            if unexpected:violations.append({'chapter':name,'block':bid,'unexpected_cells':unexpected})
            item['table_changes']=diffs
        records.append(item)
(args.run/'target-diff.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),'utf-8')
print(json.dumps(records,ensure_ascii=False,indent=2))
(args.run/'protected-cell-violations.json').write_text(json.dumps(violations,ensure_ascii=False,indent=2),'utf-8')
if violations:raise SystemExit('Unexpected protected table-cell changes; see protected-cell-violations.json')
