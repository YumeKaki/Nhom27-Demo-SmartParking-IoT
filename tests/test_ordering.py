import os
import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

os.environ.setdefault("PARKING_DB", ":memory:")
import app as api


def test_two_lifespans(tmp_path, monkeypatch):
    monkeypatch.setenv("PARKING_DB", str(tmp_path / "restart.db"))
    with TestClient(api.app) as c:
        first = c.post("/api/command", json={"action": "reset"}).json()["result"]
    with TestClient(api.app) as c:
        next_cmd = c.post("/api/command", json={"action": "arrive"}).json()["result"]
        assert next_cmd["run_id"] == first["run_id"] and next_cmd["seq"] == first["seq"] + 1


def test_http_response_belongs_to_command(monkeypatch, tmp_path):
    monkeypatch.setenv("PARKING_DB", str(tmp_path / "race.db"))
    with TestClient(api.app) as c, ThreadPoolExecutor(2) as pool:
        original = api.service.execute
        arrived, competing = threading.Event(), threading.Event()

        def interleave(action, **kw):
            result = original(action, **kw)
            if action == "arrive":
                arrived.set()
                competing.wait(0.5)
            else:
                competing.set()
            return result

        monkeypatch.setattr(api.service, "execute", interleave)
        one = pool.submit(c.post, "/api/command", json={"action": "arrive"})
        assert arrived.wait(2)
        two = pool.submit(c.post, "/api/command", json={"action": "cross_entry"})
        for future, beam in ((one, "A"), (two, "B")):
            payload = future.result().json()
            assert payload["result"]["seq"] == payload["state"]["physical"]["seq"]
            assert payload["state"]["physical"]["entry"][beam]


def test_http_storage_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("PARKING_DB", str(tmp_path / "fault.db"))
    with TestClient(api.app) as c:
        baseline = c.post("/api/command", json={"action": "reset"}).json()["result"]
        api.service.storage.con.execute("CREATE TRIGGER fail BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT,'fault'); END")
        response = c.post("/api/command", json={"action": "arrive"})
        assert response.status_code == 503 and "result" not in response.json()
        state = c.get("/api/state").json()
        assert state["physical"]["seq"] == state["reported"]["seq"] == baseline["seq"]
        assert c.get("/api/events").json()[0]["action"] == "reset"
