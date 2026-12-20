"""Real Windows BAT startup/restart/optional isolation/owned-process cleanup."""
from contextlib import ExitStack
import json,os,subprocess,sys,tempfile,time
from pathlib import Path
import httpx
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tests'))
from mqtt_e2e import free_port,wait

def run():
    with tempfile.TemporaryDirectory() as tmp:
        port,api,red=1883,8000,1880
        env=dict(os.environ,MQTT_PORT=str(port),PARKING_PORT=str(api),PARKING_NODE_RED_PORT=str(red),PARKING_ENABLE_TELEGRAM='1',TELEGRAM_BOT_TOKEN='',TELEGRAM_CHAT_ID='',PARKING_DEMO_TOKEN='',PYTHONIOENCODING='utf-8')
        folder=Path(tmp)/'state';base=f'http://127.0.0.1:{api}'
        for round in range(2):
            out=Path(os.environ['V3_EVIDENCE_DIR'])/f'launcher-round-{round+1}.log'
            with out.open('w',encoding='utf-8') as log:
                cmd=f'call "{ROOT / "RUN_V3.bat"}" --no-browser --seconds 6 --state-dir "{folder}"'
                p=subprocess.Popen(['cmd.exe','/d','/c',str(ROOT/'RUN_V3.bat'),'--no-browser','--seconds','10','--state-dir',str(folder)],cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
                try:
                    with httpx.Client(base_url=base,timeout=8) as h:
                        wait(lambda: h.get('/api/state').json()['transport']['stale'] is False,30)
                        with httpx.Client(base_url=f'http://127.0.0.1:{red}',timeout=3) as nr:
                            wait(lambda:(lambda r:r and not r.get('stale',True))(nr.get('/parking/v3/latest').json()),20)
                        if round==0:
                            r=h.post('/api/command',json={'action':'arrive'});r.raise_for_status();saved=r.json()['state']['reported']
                        else:
                            s=h.get('/api/state').json()['reported'];assert (s['run_id'],s['seq'],s['counts']['reserved'])==(saved['run_id'],saved['seq'],1)
                    assert p.wait(25)==0
                finally:
                    if p.poll() is None:p.terminate();p.wait(5)
            text=out.read_text(encoding='utf-8');assert 'READY' in text and 'STOPPED owned processes only' in text
            assert 'OPTIONAL Telegram disabled' in text
            # Native Windows checks the exact PID set owned by this launcher.
            latest=max((ROOT/'logs').glob('local-v3-*'),key=lambda d:d.stat().st_mtime)
            pids=json.loads((latest/'processes.json').read_text())
            for pid in pids.values():
                check=subprocess.run(['powershell','-NoProfile','-Command',f'if(Get-Process -Id {pid} -ErrorAction SilentlyContinue){{exit 1}}'],capture_output=True)
                assert check.returncode==0,(pid,'owned process leaked')
            print('PASS Windows BAT round',round+1,'READY on MQTT1883/API8000/NodeRED1880, durable restart, optional missing credentials isolated, owned PIDs stopped',flush=True)
        # Copy only this non-secret test log to evidence.
        evidence=Path(os.environ['V3_EVIDENCE_DIR']);evidence.mkdir(parents=True,exist_ok=True)
        (evidence/'launcher-output.log').write_text(text,encoding='utf-8')
if __name__=='__main__':run()
