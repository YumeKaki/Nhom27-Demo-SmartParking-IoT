"""Local TLS integration. Requires native Mosquitto, cryptography and Paho.
Optional PARKING_NODE_RED_JS points to a Node-RED red.js for a real flow run.
"""
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import queue
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import Request, urlopen
from urllib.error import URLError
from unittest.mock import patch

import paho.mqtt.client as mqtt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from cloud_smoke import main as probe
from device_simulator import Device
from iot_core import device_wire as w
from iot_core.cloud_mqtt import CloudBroker

PUBLIC_FLOW = ROOT / "integrations" / "node-red-v2-public-test.json"

def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        return s.getsockname()[1]


def certificates(folder):
    def material(name, issuer=None):
        key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,name)])
        issuer_name, signing = (issuer[0].subject,issuer[1]) if issuer else (subject,key)
        now = datetime.now(timezone.utc)
        spec = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer_name)
                .serial_number(x509.random_serial_number()).public_key(key.public_key())
                .not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(days=1))
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signing.public_key()),critical=False)
                .add_extension(x509.KeyUsage(digital_signature=True,content_commitment=False,
                    key_encipherment=bool(issuer),data_encipherment=False,key_agreement=False,
                    key_cert_sign=not issuer,crl_sign=not issuer,encipher_only=False,decipher_only=False),critical=True)
                .add_extension(x509.BasicConstraints(ca=issuer is None,path_length=None),critical=True))
        if issuer:
            spec = spec.add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]),critical=False)
        cert = spec.sign(signing,hashes.SHA256())
        (folder/(name+".crt")).write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        if issuer:
            (folder/"broker.key").write_bytes(key.private_bytes(serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        return cert,key
    material("localhost",material("qa-root"))
    material("untrusted")


def wait(check, timeout=20):
    deadline = time.monotonic()+timeout
    while time.monotonic()<deadline:
        if check():
            return
        time.sleep(.1)
    raise AssertionError("Timed out: "+str(check))


def run(folder,stack):
    exe = Path(os.environ["MOSQUITTO_EXE"])
    certificates(folder)
    p = port()
    user, password = "qa",secrets.token_hex(12)
    subprocess.run([str(exe.with_name("mosquitto_passwd.exe")),"-b","-c","users",user,password],
                   cwd=folder,check=True,stdout=subprocess.DEVNULL)
    (folder/"broker.conf").write_text(f"listener {p} 127.0.0.1\nallow_anonymous false\n"
        "password_file users\ncafile qa-root.crt\ncertfile localhost.crt\nkeyfile broker.key\n")
    def launch(args,env=None,logs=subprocess.DEVNULL):
        proc = subprocess.Popen(args,cwd=folder,env=env,stdout=logs,stderr=logs)
        def stop():
            if proc.poll() is None:
                proc.terminate()
                proc.wait(10)
        stack.callback(stop)
        return proc
    broker_log = stack.enter_context((folder/"broker.log").open("w"))
    broker_proc = launch([str(exe),"-c","broker.conf","-v"],logs=broker_log)
    config = dict(PARKING_MQTT_PROFILE="cloud",PARKING_CLOUD_HOST="localhost",
        PARKING_CLOUD_PORT=str(p),PARKING_CLOUD_CA=str(folder/"qa-root.crt"),
        PARKING_CLOUD_DEVICE=w.DEVICE,PARKING_CLOUD_USER=user,PARKING_CLOUD_PASSWORD=password)
    stack.enter_context(patch.dict(os.environ,config))
    def tcp_ready():
        try:
            with socket.create_connection(("127.0.0.1",p),timeout=.4): return True
        except OSError: return False
    wait(tcp_ready)
    client = w.client("tls-fixture")
    config = CloudBroker.from_env()
    challenge = "smartparking/probe/"+w.DEVICE+"/challenge"
    boot = secrets.token_hex(8)
    subscribed = threading.Event()
    client.on_connect=lambda c,u,f,r,pr:c.subscribe(challenge,1)
    client.on_subscribe=lambda c,u,m,rs,pr:subscribed.set()
    def reply(c,u,msg):
        request = json.loads(msg.payload)
        if request["boot"] == boot:
            c.publish(challenge.replace("/challenge","/reply"),msg.payload)
    client.on_message=reply
    w.start(client)
    stack.callback(client.loop_stop)
    stack.callback(client.disconnect)
    if not subscribed.wait(8):
        print((folder/"broker.log").read_text(errors="replace")[-2200:])
        raise AssertionError(f"Missing SUBACK (broker exit {broker_proc.poll()})")
    stop_ready = threading.Event()
    def ready():
        while not stop_ready.wait(.3):
            client.publish(challenge.replace("/challenge","/ready"),json.dumps(dict(v=1,boot=boot)))
    emitter = threading.Thread(target=ready,daemon=True)
    emitter.start()
    try:
        probe()
    finally:
        stop_ready.set()
        emitter.join(2)
    print("LOCAL TLS broker + independent probe + Python responder verified")
    bad=w.client("auth-negative")
    bad.username_pw_set(user,secrets.token_hex(12))
    codes=queue.Queue()
    bad.on_connect=lambda c,u,f,r,pr:codes.put(r)
    bad.connect(config.host,config.port)
    bad.loop_start()
    try:
        assert codes.get(timeout=5).is_failure
    finally:
        bad.disconnect()
        bad.loop_stop()
    with patch.dict(os.environ,PARKING_CLOUD_CA=str(folder/"untrusted.crt")):
        bad=w.client("ca-negative")
        try: bad.connect(config.host,config.port)
        except ssl.SSLCertVerificationError: pass
        else: raise AssertionError("Untrusted certificate accepted")
    bad=w.client("hostname-negative")
    try: bad.connect("127.0.0.1",config.port)
    except ssl.SSLCertVerificationError: pass
    else: raise AssertionError("Certificate without matching IP SAN accepted")
    print("LOCAL TLS rejected wrong MQTT password, untrusted CA and hostname mismatch")
    api_port=port()
    env=dict(os.environ,PARKING_MODE="mqtt_device",PARKING_PORT=str(api_port),
             DEVICE_DB=str(folder/"device.db"),MQTT_HISTORY_DB=str(folder/"history.db"),PARKING_DEMO_TOKEN="")
    backend=launch([sys.executable,str(ROOT/"app.py")],env=env)
    device=launch([sys.executable,str(ROOT/"device_simulator.py")],env=env)
    base=f"http://127.0.0.1:{api_port}"
    def fresh():
        try:
            with urlopen(base+"/api/state",timeout=1) as r:
                return not json.load(r)["transport"]["stale"]
        except URLError:
            return False
    try:
        wait(fresh)
        req=Request(base+"/api/command",data=b'{"action":"arrive"}',headers={"Content-Type":"application/json"})
        with urlopen(req,timeout=8) as r:
            body=json.load(r)
        assert body["ack"]["status"]=="executed"
        assert body["ack"]["command_id"]==body["result"]["command_id"]
        assert body["state"]["reported"]["counts"]["reserved"]==1
        with urlopen(base+"/api/events") as r:
            event=json.load(r)[0]
        assert event["seq"]==body["ack"]["seq"]==1 and event["detail"]["command_id"]==body["ack"]["command_id"]
        print("LOCAL TLS actual FastAPI + simulator + SQLite",body["ack"]["command_id"],"seq",event["seq"])
    finally:
        for proc in (device,backend):
            if proc.poll() is None:
                proc.terminate()
                proc.wait(10)
    # Start observer fixture without the earlier retained V2 state.
    client.publish(w.REPORT,b"",qos=1,retain=True).wait_for_publish(4)
    if not os.getenv("PARKING_NODE_RED_JS"):
        print("Node-RED runtime NOT RUN")
        return
    flow=json.loads(PUBLIC_FLOW.read_text(encoding="utf-8"))
    broker=next(n for n in flow if n.get("type")=="mqtt-broker")
    tls=next(n for n in flow if n.get("type")=="tls-config")
    broker["broker"]="localhost"; broker["port"]=str(p); broker["clientid"]="node-red-local-tls-qa"
    tls["ca"]=(folder/"qa-root.crt").read_text(encoding="ascii")
    tls["servername"]="localhost"; tls["verifyservercert"]=True
    out=folder/"observed.txt"
    next(n for n in flow if n.get("type")=="function" and n.get("name")=="Validate and deduplicate")["wires"][0].append("qa-sink")
    tab_id=next(n["id"] for n in flow if n.get("type")=="tab")
    flow.append(dict(id="qa-sink",type="file",z=tab_id,filename=str(out),filenameType="str",
                     appendNewline=True,createDir=False,overwriteFile="false",wires=[[]]))
    (folder/"flows.json").write_text(json.dumps(flow))
    (folder/"flows_cred.json").write_text(json.dumps({broker["id"]:{"user":user,"password":password}}))
    (folder/"settings.js").write_text('module.exports={uiHost:"127.0.0.1",credentialSecret:false};')
    logs=stack.enter_context((folder/"node.log").open("w"))
    launch(["node",os.environ["PARKING_NODE_RED_JS"],"--userDir",str(folder),"--port",str(port()),
            "--settings",str(folder/"settings.js"),"flows.json"],logs=logs)
    d=Device(":memory:")
    stack.callback(d.db.close)
    report=d.report()
    def observed():
        client.publish(w.REPORT,json.dumps(report),qos=1)
        return out.is_file() and out.stat().st_size>0
    try: wait(observed,35)
    except AssertionError:
        print((folder/"node.log").read_text(errors="replace")[-3000:])
        raise
    client.publish(w.REPORT,json.dumps(report),1)
    client.publish(w.REPORT,'{"bad":"record"}',1)
    time.sleep(1)
    observed_rows=out.read_text().splitlines()
    assert len(observed_rows)==1 and json.loads(observed_rows[0])["run_id"]==report["snapshot"]["run_id"]
    print("NODE-RED runtime: received one valid device report, suppressed duplicate, rejected malformed report")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        run(Path(tmp),stack)
