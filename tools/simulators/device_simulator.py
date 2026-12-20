"""Independent MQTT device simulator. Run tools/simulators/device_simulator.py."""
import json
import logging
import os
import sqlite3
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from iot_core import device_wire as w
from iot_core.domain import DomainError, ParkingController, now
from iot_core.storage import Storage


class Device:
    def __init__(self, path):
        self.db = Storage(path, exclusive=True)
        try:
            self.fsm = ParkingController(self.db.load_state())
        except Exception:
            self.db.close()
            raise
        self.session = str(uuid4())
        self.lock = threading.RLock()
        events = self.db.events(1)
        self.result = events[0]["detail"] if events else {
            "action":"boot", "description":"Khởi động simulator", "accepted":True,
            "seq":0, "run_id":self.fsm.state["run_id"]}
        if not events:
            self.db.save(self.fsm.state, self.result, None)

    def report(self):
        return {"session":self.session, "snapshot":self.fsm.snapshot(),
                "result":{k:v for k,v in self.result.items() if k != "request"}}

    def apply(self, cmd):
        req = cmd.model_dump(mode="json")
        cid = req["command_id"]
        if req["session"] != self.session or not time.time() < req["expires"] <= time.time()+15:
            raise DomainError("STALE_COMMAND")
        # Lookup includes old runs; receipt and state share the same SQLite commit.
        row = self.db.con.execute("SELECT detail FROM events WHERE json_extract(detail,'$.command_id')=? LIMIT 1",
                                  (cid,)).fetchone()
        if row:
            old = json.loads(row[0])
            if old["request"] != req:
                raise DomainError("COMMAND_ID_CONFLICT")
            return {"command_id":cid, "status":"duplicate", "seq":old["seq"], "run_id":old["run_id"]}
        st = self.fsm.state
        if st["seq"] != req["seq"] or st["run_id"] != req["run_id"]:
            raise DomainError("VERSION_CONFLICT")
        candidate = ParkingController(st)
        result = candidate.execute(cmd.action, slot=cmd.slot, sensor=cmd.sensor)
        result.update(run_id=candidate.state["run_id"], command_id=cid, request=req)
        self.db.save(candidate.state, result, None)
        self.fsm, self.result = candidate, result
        return {"command_id":cid, "status":"executed", "seq":result["seq"], "run_id":result["run_id"]}


def main():
    d = Device(os.getenv("DEVICE_DB", str(ROOT / "data" / "local-v3" / "device.sqlite3")))
    c = w.client("sim")
    c.will_set(w.STATUS, json.dumps({"online":False}), qos=1, retain=True)

    def pulse():
        w.send(c, w.BEAT, {"session":d.session,"at":now()})
        w.send(c, w.REPORT, d.report(), True)

    def connect(client, userdata, flags, reason, properties):
        if reason.is_failure:
            return
        with d.lock:
            d.session = str(uuid4())
            client.subscribe(w.COMMAND, qos=1)
            w.send(c, w.STATUS, {"online":True, "session":d.session}, True)
            pulse()

    def message(client, userdata, msg):
        if msg.topic != w.COMMAND or msg.retain or len(msg.payload)>2048:
            return
        with d.lock:
            try:
                cmd = w.Envelope.model_validate_json(msg.payload)
            except ValueError:
                logging.warning("Invalid command ignored")
                return
            try:
                ack = d.apply(cmd)
                w.send(c, w.REPORT, d.report(), True)
            except (DomainError, sqlite3.Error) as exc:
                ack = {"command_id":str(cmd.command_id), "status":"rejected", "reason":str(exc),
                       "storage_error":isinstance(exc,sqlite3.Error)}
            w.send(c, w.ACK, {**ack,"session":d.session})

    c.on_connect, c.on_message = connect, message
    w.start(c)
    try:
        while True:
            time.sleep(2)
            with d.lock:
                if c.is_connected():
                    pulse()
    except KeyboardInterrupt:
        pass
    finally:
        if c.is_connected():
            w.send(c,w.STATUS,{"online":False},True).wait_for_publish(2)
        c.disconnect()
        c.loop_stop()
        d.db.close()


if __name__ == "__main__":
    main()
