"""MQTT read model. No ParkingController, no speculative actuation."""
import json
import logging
import sqlite3
import threading
import time
from collections import deque
from uuid import UUID, uuid4

from . import device_wire as w
from .domain import ACTIONS, DEVICE_EVENT_ACTIONS, SENSORS, SLOTS, DomainError, ParkingController, now
from .service import PersistenceError, SnapshotPublisher
from .storage import Storage
from .layout import SCHEMA_VERSION, LAYOUT_ID

HEARTBEAT_TIMEOUT = 7


def validate_report(data, expected_device_id=w.DEVICE, extra_actions=()):
    snap, result = data["snapshot"], data["result"]
    if snap.get("schema_version") != SCHEMA_VERSION or snap.get("layout_id") != LAYOUT_ID:
        raise ValueError("Unsupported telemetry schema/layout")
    ParkingController._assert_invariants(snap)
    UUID(data["session"])
    UUID(snap["run_id"])
    if (snap["device_id"] != expected_device_id or type(snap["seq"]) is not int or snap["seq"] < 0
            or result["seq"] != snap["seq"] or result["run_id"] != snap["run_id"]
            or set(snap["sensors"]) != set(SENSORS) or set(snap["slots"]) != set(SLOTS)
            or not all(v in (None,0,1) for v in snap["sensors"].values())
            or not isinstance(snap["generated_at"],str)
            or not all(isinstance(snap[k],list) for k in ("pending","sensor_faults"))
            or not all(s in SENSORS for s in snap["sensor_faults"])
            or not isinstance(snap["cars"],dict)
            or not all(type(snap["counts"][k]) is int for k in
                       ("occupied","reserved","capacity","available","admittable","physically_free"))
            or not all(type(snap[k]) is int for k in ("entered","exited","denied_count"))
            or not all(snap[k]["state"] in ("OPEN","CLOSED") and
                       {"A","B","car"} <= snap[k].keys() for k in ("entry","exit"))
            or result["action"] not in (*ACTIONS, *DEVICE_EVENT_ACTIONS, *extra_actions, "boot") or type(result["accepted"]) is not bool
            or not isinstance(result["description"],str)):
        raise ValueError("Invalid device report")
    expected_sensors={f"IR_{slot}":int(car is not None) for slot,car in snap["slots"].items()}
    for gate,prefix in (("entry","IN"),("exit","OUT")):
        for beam in ("A","B"):
            if type(snap[gate][beam]) is not bool:
                raise ValueError("Gate sensor must be boolean")
            expected_sensors[f"{prefix}_{beam}"]=int(snap[gate][beam])
    for sensor in snap['sensor_faults']:expected_sensors[sensor]=None
    if snap['sensors']!=expected_sensors:
        raise ValueError("Sensor signals conflict with verified occupancy/gates")
    counts = snap["counts"]
    expected = ParkingController.counts(snap)
    if counts["available"] < 0 or any(counts[k] != v for k,v in expected.items()):
        raise ValueError("Reported counts conflict with occupancy or reservations")
    if result["action"] not in ("boot", *DEVICE_EVENT_ACTIONS):
        UUID(result["command_id"])
    return snap,result


class DeviceAdapter(SnapshotPublisher):
    def __init__(self, path):
        self.storage = Storage(path)
        self.snap = self.storage.load_state()
        self.condition = threading.Condition()
        self.writer = threading.Lock()
        self.subscribers = set()
        self.loop = None
        self.connected = False
        self.stream_id = str(uuid4())
        self.stream_started_at = time.time()
        self.state_revision = 0
        self.session = self.report_session = self.last_beat = None
        self.last_session = None
        self.retired_sessions = set()
        self.beat_time = self.report_time = 0
        self.messages = deque(maxlen=32)
        # Inspector tail: preserve evicted command/ACK records, not whole snapshots.
        self.command_tail = deque(maxlen=32)
        self.pending = None
        self.on_commit = None
        self.client = w.client("backend")
        self.client.on_connect = self._connect
        self.client.on_disconnect = self._disconnect
        self.client.on_message = self._message

    def _connect(self, c, userdata, flags, reason, properties):
        with self.condition:
            self.connected = not reason.is_failure
            if self.connected:
                c.subscribe([(t,1) for t in (w.STATUS,w.BEAT,w.REPORT,w.ACK)])
            self._changed()

    def _disconnect(self, *args):
        with self.condition:
            self.connected = False
            self.session = None
            self.report_time = 0
            self._changed()

    def _changed(self):
        self.state_revision += 1
        self.condition.notify_all()
        self._notify({"type":"state","data":self.public_state()})

    def _log(self, topic, payload, direction, retain=False, qos=1):
        if len(self.messages) == self.messages.maxlen:
            oldest = self.messages[-1]
            if oldest["topic"] in (w.COMMAND, w.ACK):
                self.command_tail.appendleft(oldest)
        self.messages.appendleft(dict(topic=topic,payload=payload,direction=direction,
                                      retain=retain,qos=qos,at=now()))

    def _message(self, c, userdata, msg):
        with self.condition:
            correlated_result = None
            try:
                if len(msg.payload)>1_000_000:
                    raise ValueError("oversize report")
                data = json.loads(msg.payload)
                if not isinstance(data,dict):
                    raise ValueError("object required")
                self._log(msg.topic,data,"SUB",msg.retain,msg.qos)
                if msg.topic == w.STATUS and data.get("online") is False:
                    if self.last_session and data.get("session") == self.last_session:
                        self.retired_sessions.add(self.last_session)
                        self.session = None
                        self.report_time = 0
                elif msg.topic == w.BEAT and not msg.retain:
                    session = data["session"]
                    UUID(session)
                    if session in self.retired_sessions:
                        raise ValueError("heartbeat from a retired device session")
                    if self.last_session and self.last_session != session:
                        self.retired_sessions.add(self.last_session)
                    self.session = self.last_session = session
                    self.last_beat, self.beat_time = now(), time.monotonic()
                elif msg.topic == w.REPORT:
                    report_session = data.get("session")
                    UUID(report_session)
                    if self.session is None or report_session != self.session:
                        raise ValueError("report does not match the active heartbeat session")
                    if time.monotonic() - self.beat_time >= HEARTBEAT_TIMEOUT:
                        raise ValueError("report without a fresh heartbeat")
                    snap,event = validate_report(data)
                    correlated = bool(self.pending and event.get("command_id") == self.pending["id"]
                                      and report_session == self.pending["session"])
                    new_run = bool(self.snap and snap["run_id"] != self.snap["run_id"])
                    if new_run and self.report_session == report_session:
                        if not (correlated and self.pending["action"] == event["action"] == "reset"
                                and event["accepted"] and snap["seq"] == self.snap["seq"] + 1):
                            raise ValueError("run_id changed without a new session or matching reset")
                    if self.snap and not new_run and snap["seq"] < self.snap["seq"]:
                        raise ValueError("stale sequence in the current device run")
                    if not self.snap or new_run or snap["seq"] != self.snap["seq"]:
                        self.storage.save(snap,event,(w.REPORT,snap))
                        if self.on_commit:
                            try:
                                self.on_commit(report_session, snap, event)
                            except Exception:
                                logging.exception("Post-commit notification enqueue failed")
                    elif {**snap,"generated_at":None} != {**self.snap,"generated_at":None}:
                        raise ValueError("conflicting snapshot at committed version")
                    self.snap = snap
                    self.report_session,self.report_time = report_session,time.monotonic()
                    if correlated:
                        correlated_result = event
                elif msg.topic == w.ACK and not msg.retain and self.pending:
                    if data.get("command_id")==self.pending["id"] and data.get("session")==self.pending["session"]:
                        self.pending["ack"] = data
            except (AssertionError,TypeError,AttributeError,ValueError,KeyError,sqlite3.Error) as exc:
                logging.warning("Ingestion %s: %s",msg.topic,exc)
                if isinstance(exc,sqlite3.Error):
                    self.report_session = None
                    if self.pending:
                        self.pending["error"] = "SQLite ingestion failed; verify state before retry"
            self._changed()
            if correlated_result is not None:
                self.pending.update(result=correlated_result, state=self.public_state())

    def public_state(self):
        with self.condition:
            t = time.monotonic()
            online = bool(self.connected and self.session and t-self.beat_time<HEARTBEAT_TIMEOUT)
            ready = bool(online and self.report_session==self.session and t-self.report_time<HEARTBEAT_TIMEOUT)
            return {"physical":self.snap,"reported":self.snap,"transport":{
                "kind":"MQTT_DEVICE","network_online":ready,"external_mqtt_connected":self.connected,
                "stream_id":self.stream_id,"stream_started_at":self.stream_started_at,"revision":self.state_revision,
                "device_online":online,"device_id":w.DEVICE,"last_heartbeat":self.last_beat,
                "telemetry_age":round(t-self.report_time,1) if self.report_time else None,"stale":not ready},
                "topic_messages":[*self.messages, *self.command_tail]}

    def heartbeat(self):
        # Refresh dashboard age/staleness, never manufacture a device heartbeat.
        with self.condition:
            self._changed()

    def execute_with_state(self, action, **fields):
        with self.writer,self.condition:
            if self.public_state()["transport"]["stale"]:
                raise PersistenceError("MQTT/device offline hoặc chưa đồng bộ")
            cid = str(uuid4())
            try:
                req = w.Envelope(command_id=cid,session=self.session,run_id=self.snap["run_id"],
                    seq=self.snap["seq"],expires=time.time()+5,action=action,**fields).model_dump(mode="json")
            except ValueError as exc:
                raise DomainError("Lệnh/slot/sensor MQTT không hợp lệ") from exc
            p = self.pending = dict(id=cid,session=self.session,action=action)
            try:
                if w.send(self.client,w.COMMAND,req).rc:
                    raise PersistenceError("MQTT publish failed")
                self._log(w.COMMAND,req,"PUB")
                deadline = time.monotonic()+5
                while True:
                    if "error" in p:
                        raise PersistenceError(p["error"])
                    ack = p.get("ack",{})
                    if ack.get("status")=="rejected":
                        error = PersistenceError if ack.get("storage_error") else DomainError
                        raise error(ack.get("reason","Rejected"))
                    result = p.get("result")
                    if (result and ack.get("status") in ("executed","duplicate") and
                            (ack.get("run_id"),ack.get("seq"))==(result["run_id"],result["seq"])):
                        return {"result":result,"state":p["state"],"ack":ack}
                    remaining = deadline-time.monotonic()
                    if remaining<=0 or not self.connected:
                        raise TimeoutError(f"{cid}: chưa xác minh; đọc lại state trước khi thử lại")
                    self.condition.wait(remaining)
            finally:
                self.pending = None

    def close(self):
        self.client.disconnect()
        self.client.loop_stop()
        self.storage.close()
