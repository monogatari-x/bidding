from pathlib import Path
import hashlib,shutil,subprocess,json
root=Path('/home/zk/apps/workbench');stage=root/'releases/20261110-portal-r3';backup=root/'backups/20261110-portal-r3'
manifest=json.loads((stage/'manifest.json').read_text())
for f,info in manifest['files'].items():
 p=root/'build-src'/f;h=hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
 assert h in (info['baseline_sha256'],info['modified_sha256']),'Concurrent change '+f
backup.mkdir(parents=True,exist_ok=True)
archive=backup/'frontend-before-r3.tar.gz'
if not archive.exists():
 temp=backup/'frontend-before-r3.tar.gz.tmp'
 subprocess.run(['tar','-czf',str(temp),'-C',str(root),'frontend-build'],check=True);temp.rename(archive)
subprocess.run(['cp','-a',str(stage/'src/build')+'/.',str(root/'frontend-build')+'/'],check=True)
for f in manifest['files']:
 src=root/'build-src'/f;old=backup/'source'/f
 if src.exists() and not old.exists():old.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,old)
 src.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(stage/'src'/f,src)
print('r3 released',hashlib.sha256((root/'frontend-build/index.html').read_bytes()).hexdigest(),flush=True)
script='CREDENTIALS='+repr(CREDENTIALS)+chr(10)+'BUNDLE='+repr(json.loads((stage/'bundle.json').read_text()))+chr(10)+(stage/'install-library.py').read_text()
r=subprocess.run(['docker','exec','-i','workbench-openwebui','python','-'],input=script.encode(),capture_output=True,timeout=180)
print(r.stdout.decode()[-1600:]);print(r.stderr.decode()[-500:]);print('library exit',r.returncode,flush=True)
