"""Optional actual MQTT wire-protocol bridge (requires paho-mqtt + Mosquitto).

Demo still works without it. MQTT commands are accepted only when this bridge is
explicitly enabled on a trusted *local* broker; never expose the sample broker.
"""
import json
import os
from collections import OrderedDict
from .bus import BASE
from .domain import SLOTS, DomainError
from .service import PersistenceError

COMMAND = BASE + "/cmd/command"
ACK = BASE + "/cmd/ack"


class MQTTBridge:
    def __init__(self, service, loop):
        import paho.mqtt.client as mqtt
        self.service = service
        self.loop = loop
        self.recent = OrderedDict()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="parking-dashboard-bridge")
        user = os.getenv("MQTT_USER")
        if user:
            self.client.username_pw_set(user, os.getenv("MQTT_PASSWORD", ""))

        def on_connect(client, _userdata, _flags, reason_code, _properties):
            connected = not reason_code.is_failure
            self.loop.call_soon_threadsafe(self._set_connected, connected)
            if connected:
                client.subscribe(COMMAND, qos=1)

        def on_disconnect(_client, _userdata, _flags, _reason_code, _properties):
            self.loop.call_soon_threadsafe(self._set_connected, False)

        def on_message(_client, _userdata, message):
            if message.topic != COMMAND or message.retain or len(message.payload) > 2048:
                return
            try:
                data = json.loads(message.payload.decode("utf8"))
                if not isinstance(data, dict):
                    return
                cid = data.get("command_id")
                if not isinstance(cid, str) or not cid.strip() or len(cid) > 80:
                    return
                self.loop.call_soon_threadsafe(self._command, data)
            except (UnicodeDecodeError, ValueError):
                return

        self.client.on_connect = on_connect
        self.client.on_disconnect = on_disconnect
        self.client.on_message = on_message
        service.bus.subscribe(self._forward)

    def _command(self, data):
        cid, action = data["command_id"], data.get("action")
        needs_slot = action in ("park", "leave")
        keys = {"action", "command_id", "slot"} if needs_slot else {"action", "command_id"}
        if (action not in ("arrive", "cross_entry", "clear_entry", "park", "leave", "cross_exit", "clear_exit")
                or keys != data.keys() or (needs_slot and data["slot"] not in SLOTS)):
            result = {"accepted": False, "reason": "INVALID_COMMAND"}
        elif cid in self.recent:
            previous, ack = self.recent[cid]
            result = ack if previous == data else {"accepted": False, "reason": "COMMAND_ID_CONFLICT"}
        else:
            try:
                result = self.service.execute(action, slot=data.get("slot"))
            except (DomainError, PersistenceError) as ex:
                result = {"action": action, "accepted": False, "reason": str(ex)}
            self.recent[cid] = (data, result)
            if len(self.recent) > 256:
                self.recent.popitem(last=False)
        self.client.publish(ACK, json.dumps({**result, "command_id": cid}, ensure_ascii=False), qos=1)

    def _set_connected(self, connected):
        self.service.bridge_connected = connected
        if connected:
            # Sync retained latest state on reconnect; don't replay stale commands.
            latest = self.service.last_telemetry
            if latest:
                self.client.publish(BASE + "/esp32/telemetry", json.dumps(latest, ensure_ascii=False), qos=1, retain=True)
        self.service._notify({"type": "state", "data": self.service.public_state()})

    def _forward(self, packet):
        if self.service.bridge_connected:
            self.client.publish(packet["topic"], json.dumps(packet["payload"], ensure_ascii=False), qos=1, retain=packet["retain"])

    def start(self):
        host = os.getenv("MQTT_HOST", "127.0.0.1")
        port = int(os.getenv("MQTT_PORT", "1883"))
        self.client.connect_async(host, port, keepalive=30)
        self.client.loop_start()

    def stop(self):
        self.client.loop_stop()
        self.client.disconnect()
