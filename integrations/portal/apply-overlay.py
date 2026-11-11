"""Apply reviewed files to an isolated v0.12.5 source copy only; never deploys."""
import argparse, hashlib, json
from pathlib import Path
p = argparse.ArgumentParser()
p.add_argument('source_copy', type=Path)
p.add_argument('--apply', action='store_true')
a = p.parse_args()
r = Path(__file__).resolve().parent
manifest = json.loads((r / 'manifest.json').read_text(encoding='utf-8'))
changes = []
for name, info in manifest['files'].items():
    dest = a.source_copy / name
    current = hashlib.sha256(dest.read_bytes()).hexdigest() if dest.exists() else None
    if current not in (info['baseline_sha256'], info['modified_sha256']):
        raise SystemExit('BASELINE MISMATCH: ' + name)
    data = (r / 'overlay' / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != info['modified_sha256']:
        raise SystemExit('OVERLAY MISMATCH: ' + name)
    changes.append((dest, data))
print('Verified', len(changes), 'files')
if a.apply:
    for dest, data in changes:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    print('Applied to source copy; build and deployment remain separate.')
