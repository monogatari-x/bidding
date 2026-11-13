"""Upload the frozen response release and run a preflight or its authorized apply."""
from pathlib import Path
import argparse
import json
import re
import subprocess
import sys

parser = argparse.ArgumentParser(); parser.add_argument('--apply', action='store_true'); args = parser.parse_args()
BASE = Path(__file__).resolve().parents[3]
OUT = BASE/'workbench/data/response-20261112'
record = json.loads((OUT/'current-release.json').read_text('utf-8'))
assert re.fullmatch(r'20261112-response16[45](?:-controls)?-\d{6}', record['release_id'])
remote = '/home/zk/apps/techbid/backend/releases/'+record['release_id']
opts = ['-o','BatchMode=yes','-o','ConnectTimeout=20','-o','KexAlgorithms=curve25519-sha256']
def ssh(code, timeout=180):
    result = subprocess.run(['ssh',*opts,'zk@100.67.247.46','python3 -'], input=code,
                            text=True, encoding='utf-8', capture_output=True, timeout=timeout)
    print(result.stdout, flush=True)
    if result.returncode:
        print(result.stderr[-3500:], file=sys.stderr, flush=True)
        raise SystemExit(result.returncode)
    return result
if not args.apply:
    ssh('from pathlib import Path\np=Path('+repr(remote)+')\np.mkdir(parents=True,exist_ok=True)\n')
    subprocess.run(['scp',*opts,str(Path(record['path'])/'payload.tar.gz'),
        'zk@100.67.247.46:'+remote+'/payload.tar.gz'],capture_output=True,check=True,timeout=120)
    result = ssh('from pathlib import Path\nimport tarfile,subprocess\np=Path('+repr(remote)+')\n'
        'with tarfile.open(p/"payload.tar.gz") as t:\n'
        ' assert all(not m.name.startswith("/") and ".." not in Path(m.name).parts for m in t.getmembers())\n'
        ' t.extractall(p,filter="data")\n'
        'subprocess.run(["python3",str(p/"activate.py"),str(p)],check=True)\n')
    (Path(record['path'])/'preflight.txt').write_text(result.stdout, 'utf-8')
else:
    assert (Path(record['path'])/'preflight.txt').exists(), 'Run this release preflight first'
    code = ('from pathlib import Path\nimport subprocess,hashlib\np=Path('+repr(remote)+')\n'
        'assert hashlib.sha256((p/"activate.py").read_bytes()).hexdigest()=='+repr(record['operator_sha256'])+'\n'
        'subprocess.run(["python3",str(p/"activate.py"),str(p),"--apply"],check=True)\n')
    result = ssh(code, timeout=500)
    (Path(record['path'])/'activation.txt').write_text(result.stdout,'utf-8')
