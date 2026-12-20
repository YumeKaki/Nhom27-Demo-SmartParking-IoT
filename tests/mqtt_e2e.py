"""Real wire test. Requires MOSQUITTO_EXE, Edge + Playwright, paho-mqtt."""
from contextlib import ExitStack, closing
from datetime import datetime, timezone
import json
import shutil
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time

import httpx
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from iot_core import device_wire as w
from iot_core.layout import SLOTS


def note(*values):
    print(datetime.now(timezone.utc).isoformat(timespec="milliseconds"), *values, flush=True)


def wait(fn, timeout=15):
    until = time.monotonic()+timeout
    while time.monotonic()<until:
        try:
            value = fn()
            if value:
                return value
        except httpx.TransportError:
            pass
        time.sleep(.1)
    raise AssertionError(f"Timeout: {fn}")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        return s.getsockname()[1]


def stop(p):
    if p.poll() is None:
        p.terminate()
        p.wait(8)


def run(tmp, stack):
    port, api = free_port(), free_port()
    exe = os.environ.get("MOSQUITTO_EXE","mosquitto")
    conf = tmp/"mosquitto.conf"
    conf.write_text(f"listener {port} 127.0.0.1\nallow_anonymous true\npersistence false\n")
    device_db,server_db = tmp/"device.db",tmp/"server.db"
    env=dict(os.environ,MQTT_PORT=str(port),MQTT_HOST="127.0.0.1",PARKING_MODE="mqtt_device",
             DEVICE_DB=str(device_db),MQTT_HISTORY_DB=str(server_db),PARKING_PORT=str(api),
             PARKING_DEMO_TOKEN="",MQTT_USER="",PYTHONIOENCODING="utf8")
    def launch(*args):
        p=subprocess.Popen(args,cwd=ROOT,env=env,stdout=subprocess.DEVNULL)
        stack.callback(stop,p)
        return p
    def broker():
        return launch(exe,"-c",str(conf))
    b=broker()
    packets=[]
    observer=w.client("qa-observer")
    def observed(c,u,m):
        data=json.loads(m.payload)
        packets.append((m.topic,data))
        event=data.get("result",data)
        note("WIRE",m.topic,"qos",m.qos,"retained_delivery",m.retain,
             event.get("command_id","-"),event.get("action",""),event.get("seq",""),event.get("status",""))
    observer.on_message=observed
    observer.on_connect=lambda c,u,f,r,p:c.subscribe(w.BASE+"/#",qos=1)
    observer.connect_async("127.0.0.1",port)
    observer.loop_start()
    stack.callback(observer.loop_stop)
    stack.callback(observer.disconnect)
    wait(observer.is_connected)
    srv=launch(sys.executable,"app.py")
    h=stack.enter_context(httpx.Client(base_url=f"http://127.0.0.1:{api}",timeout=9))
    def state():
        return h.get("/api/state").json()
    wait(lambda: state()["transport"]["external_mqtt_connected"])
    assert state()["physical"] is None and h.post("/api/command",json={"action":"arrive"}).status_code==503
    sim=launch(sys.executable,"device_simulator.py")
    ready=lambda: not state()["transport"]["stale"]
    wait(ready)
    red_path=Path(os.environ.get('PARKING_NODE_RED_JS',str(ROOT/'.runtime/node-red/node_modules/node-red/red.js')))
    if not red_path.exists():raise AssertionError('Node-RED runtime required for this acceptance; NOT VERIFIED')
    redport=free_port();env['PARKING_NODE_RED_PORT']=str(redport);env['PARKING_OBSERVER_ID']='qa-local-v3'
    userdir=tmp/'nodered';userdir.mkdir();flow=userdir/'flows.json'
    shutil.copyfile(ROOT/'integrations/node-red-v2-local.json',flow)
    redargs=(shutil.which('node'),str(red_path),'--userDir',str(userdir),'--settings',str(ROOT/'integrations/node-red-local.settings.cjs'),str(flow))
    red=launch(*redargs)
    redhttp=stack.enter_context(httpx.Client(base_url=f'http://127.0.0.1:{redport}',timeout=3))
    def redstate():
        r=redhttp.get('/parking/v3/latest');return r.json() if r.status_code==200 else None
    def redready():
        r=redstate();return r and not r['stale'] and r['latest']['snapshot']['seq']==state()['reported']['seq']
    wait(redready,30)
    note('PASS real Node-RED runtime subscribed retained baseline + live heartbeat; broker connected')
    browser=stack.enter_context(sync_playwright()).chromium.launch(channel="msedge")
    stack.callback(browser.close)
    page=browser.new_page()
    errors=[]
    external_requests=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.on('request',lambda r:external_requests.append(r.url) if r.url.startswith(('http://','https://')) and not r.url.startswith(str(h.base_url)) else None)
    page.goto(str(h.base_url))
    expect(page.locator("#dataQuality")).to_have_text("FRESH")
    watcher=browser.new_page()
    watcher.on("pageerror",lambda e:errors.append(str(e)))
    overview = browser.new_page()
    overview.on('pageerror', lambda error: errors.append(str(error)))
    overview.goto(str(h.base_url) + '/overview')
    watcher.goto(str(h.base_url))
    expect(watcher.locator("#dataQuality")).to_have_text("FRESH")
    expect(page.locator('#networkToggle')).to_be_hidden()
    # A late subscriber gets the retained report, not an old device command.
    late=w.client("late-observer")
    retained=[]
    late.on_connect=lambda c,u,f,r,p:c.subscribe(w.REPORT,qos=1)
    late.on_message=lambda c,u,m:retained.append((m.retain,m.qos,json.loads(m.payload)))
    late.connect("127.0.0.1",port)
    late.loop_start()
    try:
        wait(lambda:retained)
        assert retained[0][:2]==(True,1) and retained[0][2]["snapshot"]["seq"]==0
    finally:
        late.disconnect()
        late.loop_stop()
    note("PASS late subscriber retained report; seq=0 QoS=1")
    with page.expect_response(lambda r:r.url.endswith("/api/command")) as response:
        page.locator("#arrive").click()
    first=response.value.json()
    cid=first["ack"]["command_id"]
    assert first["ack"]["status"]=="executed" and first["result"]["command_id"]==cid
    expect(page.locator("#entryVehicle")).to_have_text("CAR-001")
    expect(watcher.locator("#entryVehicle")).to_have_text("CAR-001")
    expect(overview.locator('#version')).to_contain_text(first['result']['run_id'] + ' · seq ' + str(first['ack']['seq']))
    expect(overview.locator('#gates')).to_contain_text('OPEN')
    expect(overview.locator('#slots .slot')).to_have_count(len(SLOTS))
    note('PASS 3D command -> ACK + report -> 2D same run and seq', first['result']['run_id'], first['ack']['seq'])
    short = f"{cid[:8]}…{cid[-4:]}"
    for topic, seq in [("COMMAND", first["ack"]["seq"]-1), ("ACK", first["ack"]["seq"]),
                       ("TELEMETRY", first["result"]["seq"])]:
        watcher.locator("#logFilter").select_option(topic)
        row = watcher.locator("#messageLog .message-item").filter(has_text=short)
        expect(row.first).to_contain_text(f"seq={seq}")
        if topic == "ACK":
            expect(row.first).to_contain_text("ACK=executed")
    watcher.locator("#rawView").click()
    expect(watcher.locator("#messageLog pre").first).to_contain_text(cid)
    expect(page.locator("#metricReserved")).to_contain_text("1")
    req=wait(lambda:next((p for t,p in packets if t==w.COMMAND and p["command_id"]==cid),None))
    assert any(t==w.REPORT and p["result"].get("command_id")==cid for t,p in packets)
    for topic,payload in list(packets):
        if payload.get("command_id",payload.get("result",{}).get("command_id"))==cid:
            note("FIRST TRACE",topic,json.dumps(payload,ensure_ascii=False))
    w.send(observer,w.COMMAND,req)
    wait(lambda:any(t==w.ACK and p.get("command_id")==cid and p["status"]=="duplicate" for t,p in packets))
    assert state()["physical"]["seq"]==first["result"]["seq"]
    note("PASS Edge -> command -> report + ACK -> SQLite -> Edge; duplicate did not advance seq",cid)

    def command(action,**fields):
        r=h.post("/api/command",json=dict(action=action,**fields))
        r.raise_for_status()
        data=r.json()
        assert data["ack"]["seq"]==data["result"]["seq"]==data["state"]["physical"]["seq"]
        return data
    # Replayed old report cannot roll the backend back or create a Node-RED event.
    baseline=next(p for t,p in packets if t==w.REPORT and p['snapshot']['seq']==0)
    w.send(observer,w.REPORT,baseline).wait_for_publish(2)
    time.sleep(.3);assert state()['reported']['seq']==first['result']['seq']
    note('PASS replay old seq rejected by backend')
    for i in range(1,len(SLOTS)+1):
        if i==len(SLOTS):
            with ThreadPoolExecutor(2) as pool:
                responses=list(pool.map(lambda _:h.post('/api/command',json={'action':'arrive'}),range(2)))
            assert sorted(r.status_code for r in responses)==[200,409]
            assert next(r for r in responses if r.status_code==200).json()['result']['accepted']
            assert state()['reported']['counts']['reserved']==1 and state()['reported']['counts']['available']==0
            note('PASS simultaneous last-space requests: one accepted, one rejected, one reservation')
        elif i>1:
            command("arrive")
        command("cross_entry")
        command("clear_entry")
        assert command("park",slot=f"P{i}")["state"]["reported"]["counts"]["occupied"]==i
    expect(page.locator('#slotControls .slot-item')).to_have_count(len(SLOTS))
    expect(overview.locator('#slots .busy')).to_have_count(len(SLOTS))
    wait(redready)
    full=state()['reported'];assert redstate()['latest']['snapshot']['slots']==full['slots']
    history=redstate()['events'];time.sleep(2.3);assert redstate()['events']==history
    evidence=Path(os.environ.get('V3_EVIDENCE_DIR',str(tmp)))
    evidence.mkdir(parents=True,exist_ok=True)
    page.screenshot(path=str(evidence/'dashboard-3d-six-full.png'),full_page=True)
    overview.screenshot(path=str(evidence/'dashboard-2d-six-full.png'),full_page=True)
    (evidence/'six-full-observer.json').write_text(json.dumps(redstate(),ensure_ascii=False,indent=2),encoding='utf-8')
    note('PASS Node-RED six occupied slots same run/seq; heartbeat creates no duplicate event')
    assert command("arrive")["result"]["reason"]=="PARKING_FULL"
    command("leave",slot="P1")
    command("cross_exit")
    seq=command("sensor_fault",sensor="OUT_A")["result"]["seq"]
    assert h.post("/api/command",json={"action":"clear_exit"}).status_code==409
    assert state()["physical"]["exit"]["state"]=="OPEN" and state()["physical"]["seq"]==seq
    command("sensor_restore",sensor="OUT_A")
    command("clear_exit")
    note("PASS all configured slots, full denial, exit, gate fault held OPEN")

    def sql(db,stmt):
        with closing(sqlite3.connect(db)) as con,con:
            return con.execute(stmt).fetchall()
    seq=state()["physical"]["seq"]
    sql(device_db,"CREATE TRIGGER fail BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT,'device disk'); END")
    assert h.post("/api/command",json={"action":"arrive"}).status_code==503
    assert state()["physical"]["seq"]==seq
    sql(device_db,"DROP TRIGGER fail")
    sql(server_db,"CREATE TRIGGER fail BEFORE INSERT ON telemetry BEGIN SELECT RAISE(ABORT,'server disk'); END")
    assert h.post("/api/command",json={"action":"arrive"}).status_code==503
    assert state()["physical"]["seq"]==seq
    sql(server_db,"DROP TRIGGER fail")
    wait(lambda:state()["physical"]["seq"]==seq+1)
    note("PASS DB faults: device rollback; server failed ingestion, periodic report reconciled",seq+1)
    stop(b)
    wait(lambda:not state()["transport"]["external_mqtt_connected"])
    assert h.post("/api/command",json={"action":"cross_entry"}).status_code==503
    expect(page.locator("#dataQuality")).to_have_text("STALE")
    b=broker()
    wait(ready)
    expect(page.locator("#dataQuality")).to_have_text("FRESH")
    wait(redready,25)
    note('PASS Node-RED broker reconnect resynchronizes without fabricated occupancy')
    boundary=len(packets)
    stop(sim)
    wait(lambda:not state()["transport"]["device_online"])
    wait(lambda:any(t==w.STATUS and p.get("online") is False for t,p in packets[boundary:]))
    note("PASS observer received broker will online=false after killing simulator")
    sim=launch(sys.executable,"device_simulator.py")
    wait(ready)
    stop(srv)
    srv=launch(sys.executable,"app.py")
    wait(ready)
    assert state()["physical"]["seq"]==seq+1
    final=command("cross_entry")["result"]["seq"]
    expect(watcher.locator("#sensorGrid .sensor.active").filter(has_text="IN_B")).to_have_count(1)
    assert sql(server_db,"SELECT max(seq) FROM events")==[(final,)]
    assert sql(server_db,"SELECT max(seq) FROM telemetry")==[(final,)]
    assert sql(server_db,"SELECT count(*) FROM events WHERE json_extract(detail,'$.command_id')='"+cid+"'")==[(1,)]
    assert not external_requests,external_requests
    assert not errors,errors
    note("PASS broker reconnect, LWT, simulator + backend restart; final SQLite seq",final,"pageerrors=0")
    wait(redready)
    # Explicit WebSocket reconnect and snapshot: no client-side state reconstruction.
    page.reload();expect(page.locator('#dataQuality')).to_have_text('FRESH')
    expect(page.locator('#sensorGrid .sensor.active').filter(has_text='IN_B')).to_have_count(1)
    expect(overview.locator('#version')).to_contain_text('seq '+str(final))
    note('PASS 3D WebSocket reconnected to authoritative snapshot and 2D synchronized')
    latest=redstate()['latest']['snapshot'];bad=json.loads(json.dumps(next(p for t,p in reversed(packets) if t==w.REPORT)))
    bad['snapshot']['counts']['occupied']+=1
    before_rejected=redstate()['rejected'];w.send(observer,w.REPORT,bad).wait_for_publish(2)
    wait(lambda:redstate()['rejected']>before_rejected)
    assert redstate()['latest']['snapshot']['seq']==latest['seq']
    assert state()['reported']['seq']==latest['seq']
    stop(red);red=launch(*redargs);wait(redready,30)
    assert not redstate()['events'] # restart baseline is not a new execution
    stop(red)
    command('clear_entry')
    for slot in SLOTS[1:]:
        command('leave',slot=slot);command('cross_exit');command('clear_exit')
    assert state()['reported']['counts']['occupied']==0
    assert state()['reported']['counts']['reserved']==1 # admitted car still owns its reservation
    note('PASS Node-RED invalid schema/restart baseline; offline observer cannot stop commands; all six slots left')
    assert not external_requests,external_requests
    assert not errors,errors


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        run(Path(tmp),stack)
