"""One authoritative simulator; supervised loopback demo. Ctrl+C cleans up owned children."""
import argparse
from contextlib import ExitStack, closing
from datetime import datetime, timezone
import json, os, shutil, socket, subprocess, sys, time, webbrowser
from pathlib import Path
from urllib.request import urlopen
from uuid import uuid4
from iot_core.layout import SLOTS, SCHEMA_VERSION
ROOT=Path(__file__).resolve().parent

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--native',metavar='MOSQUITTO_EXE')
    parser.add_argument('--seconds',type=int)
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--no-nodered',action='store_true')
    parser.add_argument('--state-dir',type=Path,default=ROOT/'data/local-v3')
    args=parser.parse_args()
    try:import fastapi, uvicorn, websockets, paho.mqtt.client
    except ImportError:sys.exit('Install dependencies: python -m pip install -r requirements-mqtt.txt')
    native=args.native or os.getenv('MOSQUITTO_EXE') or shutil.which('mosquitto')
    if not native:
        native=next((str(p) for p in [Path('E:/Mosquitto/mosquitto.exe'),Path('C:/Program Files/mosquitto/mosquitto.exe')] if p.exists()),None)
    if not native:sys.exit('Mosquitto not found. Set MOSQUITTO_EXE or use --native PATH. No cloud fallback.')
    port,api=int(os.getenv('MQTT_PORT','1883')),int(os.getenv('PARKING_PORT','8000'))
    for n in (port,api):
        with closing(socket.socket()) as s:s.bind(('127.0.0.1',n))
    folder=args.state_dir.resolve();folder.mkdir(parents=True,exist_ok=True)
    # Paired durable stores; never silently create a new device alongside an old historian.
    paths=[folder/'device.sqlite3',folder/'server.sqlite3']
    if paths[1].exists() and not paths[0].exists():sys.exit('Unpaired historian: restore device database or choose a NEW --state-dir')
    logs=ROOT/'logs'/('local-v3-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid4().hex[:6]);logs.mkdir(parents=True)
    env=dict(os.environ,PARKING_MQTT_PROFILE='local',PARKING_MODE='mqtt_device',MQTT_HOST='127.0.0.1',MQTT_PORT=str(port),
             PARKING_PORT=str(api),DEVICE_DB=str(paths[0]),MQTT_HISTORY_DB=str(paths[1]),PYTHONIOENCODING='utf-8',PYTHONDONTWRITEBYTECODE='1',
             MQTT_USER='',MQTT_PASSWORD='',PARKING_OBSERVER_ID=uuid4().hex[:8])
    def stop(p):
        if p.poll() is None:
            p.terminate()
            try:p.wait(10)
            except subprocess.TimeoutExpired:p.kill();p.wait(5)
    with ExitStack() as stack:
        children={};optional={};metadata={}
        def launch(name,*cmd,required=True):
            stream=stack.enter_context(open(logs/(name+'.log'),'w',encoding='utf-8'))
            p=subprocess.Popen(cmd,env=env,cwd=ROOT,stdout=stream,stderr=subprocess.STDOUT)
            stack.callback(stop,p);(children if required else optional)[name]=p;metadata[name]=p.pid
            return p
        cfg=logs/'broker.conf';cfg.write_text(f'listener {port} 127.0.0.1\nallow_anonymous true\npersistence false\n')
        launch('mosquitto',native,'-c',str(cfg))
        launch('device',sys.executable,'device_simulator.py');launch('api',sys.executable,'app.py')
        url=f'http://127.0.0.1:{api}'
        for _ in range(100):
            if any(p.poll() is not None for p in children.values()):sys.exit('Core process exited; logs: '+str(logs))
            try:
                with urlopen(url+'/api/state',timeout=1) as r:state=json.load(r)
                t,s=state['transport'],state['reported']
                if t['kind']=='MQTT_DEVICE' and not t['stale'] and s['schema_version']==SCHEMA_VERSION and tuple(s['slots'])==SLOTS:break
            except (OSError,ValueError,KeyError):pass
            time.sleep(.2)
        else:sys.exit('NO-GO: no live six-slot device telemetry. Logs: '+str(logs))
        node=shutil.which('node');red=Path(os.getenv('PARKING_NODE_RED_JS',str(ROOT/'.runtime/node-red/node_modules/node-red/red.js')))
        if not args.no_nodered and node and red.is_file():
            redport=int(os.getenv('PARKING_NODE_RED_PORT','1880'))
            try:
                with closing(socket.socket()) as sock:sock.bind(('127.0.0.1',redport))
                userdir=logs/'nodered';userdir.mkdir();flow=userdir/'flows.json'
                shutil.copyfile(ROOT/'integrations/node-red-v2-local.json',flow)
                launch('nodered',node,str(red),'--userDir',str(userdir),'--settings',str(ROOT/'integrations/node-red-local.settings.cjs'),str(flow),required=False)
                print('OPTIONAL Node-RED starting on loopback',redport,flush=True)
            except OSError:print('OPTIONAL Node-RED unavailable; core continues',flush=True)
        if os.getenv('PARKING_ENABLE_TELEGRAM')=='1':
            if os.getenv('TELEGRAM_BOT_TOKEN') and os.getenv('TELEGRAM_CHAT_ID'):launch('telegram',sys.executable,'telegram_monitor.py',required=False)
            else:print('OPTIONAL Telegram disabled: local credentials missing',flush=True)
        (logs/'processes.json').write_text(json.dumps(metadata,indent=2))
        print('READY',url,url+'/overview','run_id='+s['run_id'],'seq='+str(s['seq']),'capacity='+str(s['counts']['capacity']),'logs='+str(logs),flush=True)
        if not args.no_browser:
            webbrowser.open(url);webbrowser.open(url+'/overview')
        deadline=time.monotonic()+args.seconds if args.seconds is not None else float('inf')
        warned=set()
        try:
            while time.monotonic()<deadline:
                if any(p.poll() is not None for p in children.values()):raise RuntimeError('Core component exited; see '+str(logs))
                for name,p in optional.items():
                    if p.poll() is not None and name not in warned:print('OPTIONAL STOPPED',name,flush=True);warned.add(name)
                time.sleep(.3)
        except KeyboardInterrupt:pass
    print('STOPPED owned processes only; durable SQLite and logs preserved',flush=True)
if __name__=='__main__':main()
