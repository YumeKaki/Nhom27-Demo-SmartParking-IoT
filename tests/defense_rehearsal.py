"""Replay the defense via REST + SQLite in a fresh temporary database."""
import os
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import app
from iot_core.layout import CAPACITY


def rehearse(client, db):
    def cmd(action, **fields):
        resp = client.post("/api/command", json={"action": action, **fields})
        resp.raise_for_status()
        result, state = (resp.json()[k] for k in ("result", "state"))
        p = state["physical"]
        assert result["run_id"] == p["run_id"] and result["seq"] == p["seq"]
        assert result["accepted"] or result.get("reason") == "PARKING_FULL"
        print(action, fields, "seq", p["seq"], "reported", state["reported"]["seq"],
              "O/R/N", *(p["counts"][k] for k in ("occupied","reserved","admittable")),
              "in/out", p["entry"]["state"], p["exit"]["state"], p["sensors"], result.get("reason",""))
        return p

    p = cmd("reset")
    assert p["counts"]["available"] == CAPACITY and not any(p["sensors"].values())
    for i in range(1,CAPACITY+1):
        p = cmd("arrive")
        assert p["sensors"]["IN_A"] and p["entry"]["state"] == "OPEN" and p["counts"]["reserved"] == 1
        p = cmd("cross_entry")
        assert p["sensors"]["IN_B"] and not p["sensors"]["IN_A"] and p["entry"]["state"] == "OPEN"
        p = cmd("clear_entry")
        assert p["pending"] and p["entry"]["state"] == "CLOSED" and not p["sensors"]["IN_B"]
        slot = f"P{i}"
        p = cmd("park", slot=slot)
        assert p["sensors"]["IR_"+slot] and p["counts"]["occupied"] == i and not p["counts"]["reserved"]
    p = cmd("arrive")
    assert p["last_denied"]["reason"] == "PARKING_FULL" and p["entry"]["state"] == "CLOSED"
    p = cmd("leave", slot="P1")
    assert not p["sensors"]["IR_P1"] and p["sensors"]["OUT_A"] and p["exit"]["state"] == "OPEN"
    assert cmd("cross_exit")["sensors"]["OUT_B"]
    p = cmd("clear_exit")
    assert p["exit"]["state"] == "CLOSED" and p["exited"] == 1
    cmd("arrive")
    cmd("cross_entry")
    p = cmd("sensor_fault", sensor="IN_A")
    assert p["sensors"]["IN_A"] is None
    resp = client.post("/api/command", json={"action":"clear_entry"})
    assert resp.status_code == 409
    q = client.get("/api/state").json()["physical"]
    assert q["entry"] == p["entry"] and q["entry"]["state"] == "OPEN" and q["seq"] == p["seq"]
    print("clear_entry fault: HTTP 409; unchanged seq", q["seq"])
    cmd("sensor_restore", sensor="IN_A")
    seq = cmd("clear_entry")["seq"]
    cmd("network_off")
    p = cmd("park", slot="P1")
    q = client.get("/api/state").json()
    assert p["counts"]["occupied"] == CAPACITY and q["reported"]["seq"] == seq and q["transport"]["stale"]
    p = cmd("network_on")
    q = client.get("/api/state").json()
    assert q["reported"]["seq"] == p["seq"] and not q["transport"]["stale"]
    with closing(sqlite3.connect(db)) as con:
        row = con.execute("select seq,action from events order by id desc limit 1").fetchone()
        tele = con.execute("select seq from telemetry order by id desc limit 1").fetchone()
    assert row == (p["seq"], "network_on") and tele == (p["seq"],)
    print("PASS rehearsal; SQLite latest event", row, "telemetry", tele, "run_id", p["run_id"])


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "rehearsal.db")
        os.environ.update(PARKING_MODE='legacy_bus', PARKING_DB=db, MQTT_HOST="", PARKING_DEMO_TOKEN="")
        with TestClient(app) as client:
            rehearse(client, db)
