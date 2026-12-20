from fastapi.testclient import TestClient
import app as api


def test_listener_failure_after_commit(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("PARKING_DB", str(tmp_path/"bus.db"))
    with TestClient(api.app) as c:
        received = []
        def broken(packet):
            raise RuntimeError("listener offline")
        api.service.bus.subscribe(broken)
        api.service.bus.subscribe(received.append)
        response = c.post("/api/command", json={"action":"arrive"})
        assert response.status_code == 200
        seq = response.json()["result"]["seq"]
        assert c.get("/api/events").json()[0]["seq"] == seq
        assert received[-1]["payload"]["seq"] == seq
        assert "listener offline" in caplog.text
