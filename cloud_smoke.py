"""Independent MQTT subscriber and challenge publisher. No parking commands."""
import json
import queue
import re
import secrets
import sys
import time

import paho.mqtt.client as mqtt
from iot_core.cloud_mqtt import CloudBroker

TOKEN = re.compile(r"[0-9a-f]{16}")


def exchange(client, events, base, timeout=90):
    session = challenge = None
    end = time.monotonic() + timeout
    while (remaining := end - time.monotonic()) > 0:
        try:
            kind, value = events.get(timeout=remaining)
        except queue.Empty:
            break
        if kind == "error":
            raise RuntimeError(value)
        if kind != "packet":
            continue
        topic, payload, retained = value
        if retained or len(payload) > 128:
            continue
        try:
            body = json.loads(payload)
        except (ValueError, UnicodeError):
            continue
        if type(body) is not dict or type(body.get("v")) is not int or body["v"] != 1:
            continue
        boot = body.get("boot")
        if not isinstance(boot, str) or not TOKEN.fullmatch(boot):
            continue
        if topic == base + "/ready" and set(body) == {"v","boot"}:
            if boot != session:
                session, challenge = boot, secrets.token_hex(8)
                print("RX ready boot=" + boot, flush=True)
            packet = json.dumps(dict(v=1, boot=session, id=challenge), separators=(",", ":"))
            info = client.publish(base + "/challenge", packet, qos=1, retain=False)
            if info.rc:
                raise RuntimeError("Challenge publish failed")
            print("TX challenge id=" + challenge, flush=True)
        elif (topic == base + "/reply" and session is not None and boot == session
              and set(body) == {"v","boot","id"} and body["id"] == challenge):
            print("RX correlated reply boot=" + boot + " id=" + challenge, flush=True)
            return
    raise TimeoutError("Missing fresh ready or correlated device reply")


def main():
    config = CloudBroker.from_env()
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="parking-probe-" + secrets.token_hex(4))
    config.configure(client)
    events = queue.Queue(maxsize=128)
    def emit(item):
        try:
            events.put_nowait(item)
        except queue.Full:
            pass
    base = "smartparking/probe/" + config.device
    def connected(c, userdata, flags, reason, props):
        if reason.is_failure:
            emit(("error", "Broker rejected connection: " + str(reason)))
        else:
            c.subscribe([(base + "/ready", 1), (base + "/reply", 1)])
    def subscribed(c, userdata, mid, reasons, props):
        if any(code.is_failure for code in reasons):
            emit(("error", "Broker denied subscription"))
    def message(c, userdata, msg):
        if len(msg.payload) <= 128:
            emit(("packet", (msg.topic, msg.payload, msg.retain)))
    client.on_connect, client.on_subscribe, client.on_message = connected, subscribed, message
    client.connect_timeout = 10
    client.connect(config.host, config.port, 20)
    client.loop_start()
    try:
        exchange(client, events, base)
    finally:
        client.disconnect()
        client.loop_stop()


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as exc:
        sys.exit(str(exc))
