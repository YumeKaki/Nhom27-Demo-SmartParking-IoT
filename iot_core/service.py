"""Orchestration: authoritative device FSM -> topic transport -> historian -> UI."""
from __future__ import annotations
import asyncio
import sqlite3
import threading
from copy import deepcopy
from .bus import BASE, LocalTopicBus
from .domain import ParkingController, DomainError, now
from .storage import Storage


class PersistenceError(RuntimeError):
    pass


class SnapshotPublisher:
    def _notify(self, item: dict):
        def deliver():
            for q in list(self.subscribers):
                if q.full():
                    q.get_nowait()
                q.put_nowait(item)
        if self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(deliver)
        else:
            deliver()


class ParkingService(SnapshotPublisher):
    def __init__(self, db_path: str):
        self.storage = Storage(db_path)
        self.controller = ParkingController(self.storage.load_state())
        self.bus = LocalTopicBus()
        self.bus.subscribe(self._consume_topic)
        self.lock = threading.RLock()
        self.subscribers: set[asyncio.Queue] = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.last_telemetry: dict | None = None
        self.last_heartbeat: str | None = None
        self.bridge_connected = False
        # Reconstruct last known server-facing data after a server restart.
        historic = self.storage.telemetry(limit=100)
        for rec in historic:
            if rec["topic"] == BASE + "/esp32/telemetry":
                self.last_telemetry = rec["payload"]
                self.last_heartbeat = rec["at"]
                break
        if self.controller.state["network_online"]:
            self.publish_telemetry()

    def _consume_topic(self, packet: dict):
        """Transport-to-read-model boundary: only delivered telemetry changes the dashboard."""
        if packet["topic"] == BASE + "/esp32/telemetry":
            self.last_telemetry = deepcopy(packet["payload"])
            self.last_heartbeat = packet["at"]
        elif packet["topic"] == BASE + "/esp32/keep_alive":
            self.last_heartbeat = packet["at"]

    def publish_telemetry(self):
        with self.lock:
            if not self.controller.state["network_online"]:
                return None
            snap = self.controller.snapshot()
            topic = BASE + "/esp32/telemetry"
            self.storage.add_telemetry(topic, snap)
            packet = self.bus.publish(topic, snap, retain=True)
            self._notify({"type": "state", "data": self.public_state()})
            return packet

    def heartbeat(self):
        with self.lock:
            if not self.controller.state["network_online"]:
                return
            snap = self.controller.snapshot()
            packet = self.bus.publish(BASE + "/esp32/keep_alive", {
                "device_id": snap["device_id"], "seq": snap["seq"], "status": "online", "at": now()
            })
            self._notify({"type": "heartbeat", "data": self.public_state()})

    def execute(self, action: str, *, slot: str | None = None, sensor: str | None = None) -> dict:
        with self.lock:
            candidate = ParkingController(self.controller.state)
            result = candidate.execute(action, slot=slot, sensor=sensor)
            snap = candidate.snapshot()
            result["run_id"] = snap["run_id"]
            topic = BASE + "/esp32/telemetry"
            try:
                self.storage.save(candidate.state, result, (topic, snap) if snap["network_online"] else None)
            except sqlite3.Error as exc:
                raise PersistenceError("Không lưu được lệnh; trạng thái chưa thay đổi") from exc
            self.controller = candidate
            if snap["network_online"]:
                self.bus.publish(topic, snap, retain=True)
                self.bus.publish(BASE + "/esp32/events", result)
                if not result.get("accepted", True) or action == "sensor_fault":
                    self.bus.publish(BASE + "/esp32/alerts", result)
            self._notify({"type": "state", "data": self.public_state(), "result": result})
            return result

    def execute_with_state(self, action: str, **kwargs) -> dict:
        with self.lock:
            result = self.execute(action, **kwargs)
            return {"result": result, "state": self.public_state()}

    def public_state(self) -> dict:
        with self.lock:
            physical = self.controller.snapshot()
            return {
                "physical": physical,
                "reported": deepcopy(self.last_telemetry),
                "transport": {
                    "kind": "MQTT_BROKER" if self.bridge_connected else "VIRTUAL_PUBSUB",
                    "network_online": physical["network_online"],
                    "last_heartbeat": self.last_heartbeat,
                    "stale": not physical["network_online"] or self.last_telemetry is None,
                    "external_mqtt_connected": self.bridge_connected,
                },
                "topic_messages": list(self.bus.messages)[:22],
            }

    def close(self):
        self.storage.close()
