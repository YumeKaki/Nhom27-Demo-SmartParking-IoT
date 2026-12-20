from uuid import uuid4
from fastapi.testclient import TestClient
from tools.diagnostics.wokwi_http_probe import DEVICE, make_bridge


def test_challenge_requires_poll_and_matching_boot_session_nonce_counter():
    session, boot = uuid4(), str(uuid4())
    clock = [1]
    log = []
    c = TestClient(make_bridge("local-test", session, clock=lambda: clock[0], emit=log.append))
    c.headers.update({"Authorization":"Bearer local-test"})
    def send(op, n, **changes):
        body = dict(device=DEVICE, session=str(session), boot=boot, counter=n)
        body.update(changes)
        return c.post("/device/"+op, json=body)
    assert send("poll",1).status_code == 409
    assert send("ready",1, session=str(uuid4())).status_code == 409
    assert send("ready",1).status_code == 200
    assert send("ready",1).status_code == 409
    assert send("heartbeat",2, boot=str(uuid4())).status_code == 409
    assert send("result",2,request_id=str(uuid4()),answer="a"*32).status_code == 409
    challenge = send("poll",2).json()
    fields=dict(request_id=challenge["request_id"], answer=challenge["nonce"])
    assert send("result",3,**{**fields, "request_id":str(uuid4())}).status_code == 409
    assert send("result",3,**{**fields, "answer":"0"*32}).status_code == 409
    assert send("result",3,**fields).status_code == 200
    assert send("result",4,**fields).status_code == 409
    assert "request_id" not in send("poll",4).json()
    assert send("telemetry",5,uptime_ms=700).status_code == 200
    assert sum("REPLY_MATCHED" in line for line in log) == 1
    assert all("local-test" not in line and fields["answer"] not in line for line in log)
    clock[0] += 601
    assert send("heartbeat",6).status_code == 401


def test_restricted_surface_and_limits():
    c = TestClient(make_bridge("local-test", uuid4()))
    assert c.post("/device/ready",json={}).status_code == 401
    c.headers["Authorization"]="Bearer wrong"
    assert c.post("/device/ready",json={}).status_code == 401
    c.headers["Authorization"]="Bearer local-test"
    assert c.post("/device/ready",json={"bad":"x"*1024}).status_code == 413
    assert c.post("/device/ready",json={"bad":True}).status_code == 422
    assert c.post("/device/ready",content=b"abc").status_code == 415
    assert c.get("/device/poll").status_code == 405
    for path in ("/docs","/openapi.json","/api/state","/api/command","/admin"):
        assert c.get(path).status_code == 404
    for i in range(40):
        response=c.post("/device/ready",json={})
    assert response.status_code == 429
