"""Install pinned optional Node-RED runtime; Internet required only during setup."""
import base64,hashlib,io,json,shutil,subprocess,tarfile,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def get(url):
    with urllib.request.urlopen(url,timeout=60) as r:return r.read()
def main():
    node=shutil.which('node')
    if not node:raise SystemExit('Install supported Node.js first (tested Node 24)')
    npm=ROOT/'.runtime/npm/package/bin/npm-cli.js'
    if not npm.exists():
        meta=json.loads(get('https://registry.npmjs.org/npm/12.2.3'))
        raw=get(meta['dist']['tarball']);algorithm,digest=meta['dist']['integrity'].split('-',1)
        if algorithm!='sha512' or base64.b64encode(hashlib.sha512(raw).digest()).decode()!=digest:raise ValueError('npm integrity mismatch')
        dest=ROOT/'.runtime/npm';dest.mkdir(parents=True,exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz') as archive:archive.extractall(dest,filter='data')
    runtime=ROOT/'.runtime/node-red';runtime.mkdir(parents=True,exist_ok=True)
    for name in ('package.json','package-lock.json'):shutil.copyfile(ROOT/'integrations/node-red-runtime'/name,runtime/name)
    subprocess.run([node,str(npm),'ci','--prefix',str(runtime),'--ignore-scripts','--no-audit','--no-fund'],check=True)
    print('Optional Node-RED runtime installed for public-test observation')
if __name__=='__main__':main()
