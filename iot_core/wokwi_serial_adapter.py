"""RFC2217 transport adapter for a real Wokwi ESP32 device controller."""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections import deque
from uuid import UUID, uuid4

from . import device_wire as w
from .device_adapter import validate_report
from .domain import DomainError, now
from .service import PersistenceError, SnapshotPublisher
from .storage import Storage

DEVICE_ID = "ESP32-WOKWI-01"
TELEMETRY_TOPIC = f"wokwi/{DEVICE_ID}/telemetry"
MAX_FRAME_BYTES = 64 * 1024


DEMO_COMMANDS = frozenset(("DEMO STATUS", "DEMO P2 ON", "DEMO P2 OFF", "DEMO ENTRY", "DEMO EXIT P2", "DEMO RESET"))


class SerialEnvelope(w.Envelope):
    def validate_action(self):
        if self.action in DEMO_COMMANDS and self.slot is None and self.sensor is None:
            return self
        return super().validate_action()


class WokwiSerialAdapter(SnapshotPublisher):
    def __init__(self, path: str, serial_url: str = "rfc2217://127.0.0.1:4000",
                 command_timeout: float = 5.0):
        self.storage = Storage(path)
        self.snap = self.storage.load_state()
        self.serial_url = serial_url
        self.command_timeout = command_timeout
        self.condition = threading.Condition()
        self.writer = threading.Lock()
        self.write_lock = threading.Lock()
        self.subscribers = set()
        self.loop = None
        self.connected = False
        self.session = self.report_session = None
        self.boot_id = self._load_boot_id()
        self._candidate_boot_id = None
        self._session_boot_changed = False
        self._hello_run_id = None
        self._hello_seq = None
        self.last_beat = None
        self.beat_time = self.report_time = 0.0
        self.messages = deque(maxlen=64)
        self.pending = None
        # A server-instance revision orders WebSocket/HTTP responses in the browser.
        # This is transport metadata, not the device's persistent state sequence.
        self.stream_id = str(uuid4())
        self.stream_started_at = time.time()
        self.state_revision = 0
        self._input_evidence = None
        self._input_evidence_time = 0.0
        self._serial = None
        self._stop = threading.Event()
        self._thread = None
        self._ping_ids = set()
        self._last_ping_sent = 0.0

    def _load_boot_id(self):
        with self.storage.lock, self.storage.con:
            self.storage.con.execute("""
                CREATE TABLE IF NOT EXISTS wokwi_serial_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)
            row = self.storage.con.execute(
                "SELECT value FROM wokwi_serial_meta WHERE key='boot_id'"
            ).fetchone()
        return row["value"] if row else None

    def _save_boot_id(self, boot_id: str):
        with self.storage.lock, self.storage.con:
            self.storage.con.execute(
                "INSERT INTO wokwi_serial_meta(key,value) VALUES('boot_id',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (boot_id,),
            )

    def start(self):
        with self.condition:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="wokwi-rfc2217", daemon=True)
            self._thread.start()

    def _changed(self):
        self.state_revision += 1
        self.condition.notify_all()
        self._notify({"type": "state", "data": self.public_state()})

    def _log(self, topic, payload, direction):
        self.messages.appendleft(dict(topic=topic, payload=payload, direction=direction,
                                      retain=False, qos=0, at=now()))

    def _write(self, frame: dict):
        encoded = (json.dumps(frame, separators=(",", ":"), ensure_ascii=True) + "\n").encode("utf-8")
        if len(encoded) > MAX_FRAME_BYTES:
            raise ValueError("Serial frame exceeds configured size limit")
        with self.write_lock:
            serial_port = self._serial
            if serial_port is None:
                raise ConnectionError("Wokwi RFC2217 serial link is not open")
            serial_port.write(encoded)
            serial_port.flush()
        self._log("wokwi/serial/" + frame.get("message_type", "unknown"), frame, "PUB")

    def _send_ping(self):
        ping_id = str(uuid4())
        self._ping_ids.add(ping_id)
        if len(self._ping_ids) > 16:
            self._ping_ids.pop()
        host_monotonic = time.monotonic()
        self._write({
            "message_type": "ping",
            "version": 1,
            "device_id": DEVICE_ID,
            "ping_id": ping_id,
            "timestamp": now(),
            "host_time_unix": time.time(),
            "host_monotonic": host_monotonic,
            "payload": {},
        })
        self._last_ping_sent = host_monotonic

    def _begin_session(self, boot_id: str, run_id: str, seq: int):
        if self.session and self.pending and self.pending["session"] == self.session:
            self.pending["error"] = "Wokwi device session changed before command verification"
        self._candidate_boot_id = boot_id
        self._session_boot_changed = boot_id != self.boot_id
        self._hello_run_id = run_id
        self._hello_seq = seq
        self._input_evidence = None  # Never reuse pin readings across sessions/boots.
        self._input_evidence_time = 0.0
        self.session = str(uuid4())
        self.report_session = None
        self._write({
            "message_type": "session_start",
            "version": 1,
            "device_id": DEVICE_ID,
            "session_id": self.session,
            "timestamp": now(),
            "host_time_unix": time.time(),
            "host_monotonic": time.monotonic(),
            "payload": {},
        })

    def _accept_report(self, frame: dict):
        session_id = frame.get("session_id")
        if not self.session or session_id != self.session:
            raise ValueError("Report session does not match the active RFC2217 session")
        payload = frame.get("payload")
        if not isinstance(payload, dict):
            raise ValueError("Report payload must be an object")
        normalized = {
            "session": session_id,
            "snapshot": payload.get("snapshot"),
            "result": payload.get("result"),
        }
        snap, event = validate_report(normalized, expected_device_id=DEVICE_ID, extra_actions=DEMO_COMMANDS)
        if (frame.get("message_type") == "session_ready" and
                (snap["run_id"] != self._hello_run_id or
                 snap["seq"] < self._hello_seq or
                 frame.get("run_id") != snap["run_id"] or
                 frame.get("seq") != snap["seq"])):
            raise ValueError("Session report does not match the active HELLO state")
        boot_rebase = (
            frame.get("message_type") == "session_ready" and
            self.report_session != session_id and
            self._session_boot_changed and
            snap["run_id"] == self._hello_run_id and
            snap["seq"] >= self._hello_seq
        )
        if self.snap:
            if (snap["seq"] < self.snap["seq"] or
                    (snap["seq"] == self.snap["seq"] and snap["run_id"] != self.snap["run_id"])) \
                    and not boot_rebase:
                raise ValueError("Stale device report; persisted state was not replaced")
            if not boot_rebase and snap["seq"] == self.snap["seq"] and {
                    **snap, "generated_at": None} != {**self.snap, "generated_at": None}:
                raise ValueError("Conflicting snapshot at an already committed sequence")
        if (not self.snap or snap["seq"] != self.snap["seq"] or
                snap["run_id"] != self.snap["run_id"]):
            self.storage.save(snap, event, (TELEMETRY_TOPIC, snap))
        if self._candidate_boot_id:
            self._save_boot_id(self._candidate_boot_id)
            self.boot_id = self._candidate_boot_id
        self._session_boot_changed = False
        self.snap = snap
        self.report_session = session_id
        self.report_time = time.monotonic()
        self._log(TELEMETRY_TOPIC, snap, "SUB")
        if (self.pending and event.get("command_id") == self.pending["id"] and
                session_id == self.pending["session"]):
            self.pending.update(result=event, state=self.public_state())

    def _handle_frame(self, frame: dict):
        if not isinstance(frame, dict):
            raise ValueError("JSON Lines frame must be an object")
        kind = frame.get("message_type")
        if not isinstance(kind, str):
            raise ValueError("Missing message_type")
        self._log("wokwi/serial/" + kind, frame, "SUB")
        with self.condition:
            if frame.get("device_id") != DEVICE_ID:
                raise ValueError("Unexpected Wokwi device identity")
            if kind == "hello":
                UUID(frame["boot_id"])
                run_id = str(UUID(frame["run_id"]))
                seq = frame.get("seq")
                if type(seq) is not int or seq < 0:
                    raise ValueError("HELLO sequence must be a non-negative integer")
                if frame.get("version") != 1:
                    raise ValueError("Unsupported serial protocol version")
                if self.session is None or self._candidate_boot_id != frame["boot_id"]:
                    self._begin_session(frame["boot_id"], run_id, seq)
            elif kind == "pong":
                ping_id = frame.get("ping_id")
                if ping_id in self._ping_ids:
                    self._ping_ids.discard(ping_id)
                    self.last_beat = now()
                    self.beat_time = time.monotonic()
                    # Only a PONG for a ping we actually issued can update pin evidence.
                    # The pin evidence must also refer to the accepted device session.
                    raw = frame.get("gpio_raw")
                    stable = frame.get("gpio_debounced")
                    names = ("IR_P1", "IR_P2", "IR_P3", "IR_P4", "IR_P5", "IR_P6",
                             "IN_A", "IN_B", "OUT_A", "OUT_B")
                    if (self.session and self.report_session == self.session and
                            frame.get("session_id") == self.session and
                            frame.get("boot_id") == self.boot_id and
                            self.snap and frame.get("run_id") == self.snap.get("run_id") and
                            type(frame.get("seq")) is int and
                            isinstance(raw, dict) and isinstance(stable, dict) and
                            all(type(raw.get(k)) is int and raw[k] in (0, 1) and
                                type(stable.get(k)) is int and stable[k] in (-1, 0, 1)
                                for k in names) and
                            type(frame.get("input_baseline_ready")) is bool):
                        self._input_evidence = {
                            "raw": {k: raw[k] for k in names},
                            "debounced": {k: stable[k] for k in names},
                            "baseline_ready": frame["input_baseline_ready"],
                            "seq": frame["seq"],
                            "run_id": frame["run_id"],
                            "boot_id": frame["boot_id"],
                            "oled": frame.get("oled") if isinstance(frame.get("oled"), dict) else None,
                            "storage_fault": frame.get("storage_fault") is True,
                        }
                        self._input_evidence_time = time.monotonic()
            elif kind in ("session_ready", "telemetry"):
                if kind == "session_ready" and frame.get("session_id") != self.session:
                    raise ValueError("Session acknowledgement does not match")
                self._accept_report(frame)
            elif kind == "ack":
                if (self.pending and frame.get("session_id") == self.pending["session"] and
                        frame.get("command_id") == self.pending["id"]):
                    if frame.get("status") not in ("executed", "duplicate", "rejected"):
                        raise ValueError("Unsupported ACK status")
                    if (type(frame.get("seq")) is not int or
                            frame.get("run_id") != self.snap.get("run_id")):
                        raise ValueError("ACK run/sequence does not match the current device state")
                    if frame["status"] == "rejected" and frame["seq"] != self.snap.get("seq"):
                        raise ValueError("Rejected ACK must preserve the committed sequence")
                    self.pending["ack"] = frame
            elif kind == "error":
                if (self.pending and frame.get("session_id") == self.pending["session"] and
                        frame.get("command_id") == self.pending["id"]):
                    self.pending["error"] = str(frame.get("reason", "Device rejected protocol frame"))
            else:
                raise ValueError(f"Unsupported serial message_type: {kind}")
            self._changed()

    def _run(self):
        try:
            import serial
        except ImportError as exc:
            with self.condition:
                self.pending = {"error": "pyserial is required; install firmware/wokwi_serial/requirements.txt"}
                self._changed()
            logging.error("Wokwi serial mode requires pyserial: %s", exc)
            return

        delay = 0.5
        while not self._stop.is_set():
            try:
                port = serial.serial_for_url(self.serial_url, baudrate=115200,
                                             timeout=0.15)
                self._serial = port
                with self.condition:
                    self.connected = True
                    self.session = self.report_session = None
                    self._candidate_boot_id = None
                    self._session_boot_changed = False
                    self._hello_run_id = self._hello_seq = None
                    self._ping_ids.clear()
                    self._input_evidence = None
                    self._input_evidence_time = 0.0
                    self._changed()
                delay = 0.5
                serial_buffer = bytearray()
                while not self._stop.is_set():
                    chunk = port.read(4096)
                    if chunk:
                        serial_buffer.extend(chunk)
                        while True:
                            newline = serial_buffer.find(b"\n")
                            if newline < 0:
                                break
                            line = bytes(serial_buffer[:newline]).rstrip(b"\r")
                            del serial_buffer[:newline + 1]
                            if len(line) > MAX_FRAME_BYTES:
                                raise ValueError("Oversized serial frame")
                            if not line:
                                continue
                            frame = json.loads(line.decode("utf-8"))
                            self._handle_frame(frame)
                        if len(serial_buffer) > MAX_FRAME_BYTES:
                            raise ValueError("Unterminated serial frame exceeds size limit")
                    if time.monotonic() - self._last_ping_sent >= 2.0:
                        self._send_ping()
            except (serial.SerialException, OSError, ConnectionError, ValueError,
                    UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError,
                    sqlite3.Error) as exc:
                if not self._stop.is_set():
                    logging.warning("Wokwi RFC2217 link unavailable: %s", exc)
            finally:
                port = self._serial
                self._serial = None
                if port is not None:
                    try:
                        port.close()
                    except OSError:
                        logging.warning("Could not close the Wokwi RFC2217 connection cleanly")
                with self.condition:
                    self.connected = False
                    self.session = self.report_session = None
                    self._candidate_boot_id = None
                    self._session_boot_changed = False
                    self._hello_run_id = self._hello_seq = None
                    self._input_evidence = None
                    self._input_evidence_time = 0.0
                    if self.pending:
                        self.pending["error"] = "Wokwi serial disconnected before command verification"
                    self._changed()
            if not self._stop.wait(delay):
                delay = min(delay * 2, 4.0)

    def public_state(self):
        with self.condition:
            t = time.monotonic()
            online = bool(self.connected and self.beat_time and t - self.beat_time < 7)
            ready = bool(online and self.session and self.report_session == self.session and
                         t - self.report_time < 7)
            input_age = (t - self._input_evidence_time) if self._input_evidence_time else None
            gpio = None
            if (self._input_evidence and self.session == self.report_session and
                    self._input_evidence["boot_id"] == self.boot_id):
                gpio = {**self._input_evidence,
                        "sample_age": round(input_age, 1),
                        "fresh": bool(ready and input_age < 7)}
            return {
                "physical": self.snap,
                "reported": self.snap,
                "transport": {
                    "kind": "WOKWI_SERIAL",
                    "stream_id": self.stream_id,
                    "stream_started_at": self.stream_started_at,
                    "revision": self.state_revision,
                    "boot_id": self.boot_id if self.report_session else None,
                    "session_id": self.report_session,
                    "gpio": gpio,
                    "network_online": ready,
                    "external_mqtt_connected": False,
                    "device_online": online,
                    "device_id": DEVICE_ID,
                    "last_heartbeat": self.last_beat,
                    "telemetry_age": round(t - self.report_time, 1) if self.report_time else None,
                    "stale": not ready,
                },
                "topic_messages": list(self.messages),
            }

    def heartbeat(self):
        with self.condition:
            self._changed()

    def execute_with_state(self, action, **fields):
        with self.writer, self.condition:
            if self.public_state()["transport"]["stale"]:
                raise PersistenceError("Wokwi RFC2217 device offline or telemetry not synchronized")
            cid = str(uuid4())
            issued_at = time.time()
            issued_monotonic = time.monotonic()
            timeout = 25.0 if action in DEMO_COMMANDS else self.command_timeout
            expires_at = issued_at + timeout
            try:
                envelope = SerialEnvelope(
                    command_id=cid,
                    session=self.session,
                    run_id=self.snap["run_id"],
                    seq=self.snap["seq"],
                    expires=expires_at,
                    action=action,
                    **fields,
                ).model_dump(mode="json")
            except ValueError as exc:
                raise DomainError("Lệnh/slot/sensor serial không hợp lệ") from exc
            req = {
                "message_type": "command",
                "version": 1,
                "device_id": DEVICE_ID,
                "session_id": envelope["session"],
                "run_id": envelope["run_id"],
                "command_id": envelope["command_id"],
                "seq": envelope["seq"],
                "timestamp": now(),
                "issued_at": issued_at,
                "issued_monotonic": issued_monotonic,
                "expires": envelope["expires"],
                "payload": {
                    "action": action,
                    **{key: value for key, value in fields.items() if value is not None},
                },
            }
            pending = self.pending = {"id": cid, "session": self.session}
            try:
                try:
                    self._write(req)
                except (ConnectionError, OSError) as exc:
                    raise PersistenceError("Could not send command to Wokwi serial device") from exc
                deadline = issued_monotonic + timeout
                while True:
                    if "error" in pending:
                        raise PersistenceError(pending["error"])
                    ack = pending.get("ack", {})
                    if ack.get("status") == "rejected":
                        error = PersistenceError if ack.get("storage_error") else DomainError
                        raise error(ack.get("reason", "Wokwi device rejected the command"))
                    result = pending.get("result")
                    if (result and ack.get("status") in ("executed", "duplicate") and
                            (ack.get("run_id"), ack.get("seq")) ==
                            (result["run_id"], result["seq"])):
                        return {"result": result, "state": pending["state"], "ack": ack}
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not self.connected:
                        raise TimeoutError(f"{cid}: no verified Wokwi ACK/report; read state before retry")
                    self.condition.wait(remaining)
            finally:
                self.pending = None

    def close(self):
        self._stop.set()
        port = self._serial
        if port is not None:
            try:
                port.close()
            except OSError:
                logging.warning("Could not close the Wokwi RFC2217 connection cleanly")
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2)
        self.storage.close()
