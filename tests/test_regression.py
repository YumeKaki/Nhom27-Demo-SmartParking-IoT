import json
import sqlite3
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from iot_core.bus import BASE
from iot_core.domain import ParkingController, DomainError
from iot_core.mqtt_bridge import MQTTBridge
from iot_core.service import ParkingService


@pytest.mark.parametrize("sensor", ["IN_A", "IN_B", "OUT_A", "OUT_B"])
def test_clear_needs_both_sensors(sensor):
    c = ParkingController()
    c.execute("arrive")
    c.execute("cross_entry")
    gate = "entry"
    if sensor.startswith("OUT"):
        c.execute("clear_entry")
        c.execute("park", slot="P1")
        c.execute("leave", slot="P1")
        c.execute("cross_exit")
        gate = "exit"
    c.execute("sensor_fault", sensor=sensor)
    before = c.state
    with pytest.raises(DomainError):
        c.execute("clear_" + gate)
    assert c.state == before and before[gate]["state"] == "OPEN"
    c.execute("sensor_restore", sensor=sensor)
    c.execute("clear_" + gate)
    assert c.state[gate]["state"] == "CLOSED"


def test_failed_write_is_invisible(tmp_path):
    path = str(tmp_path / "test.db")
    svc = ParkingService(path)
    committed = svc.execute("arrive")
    before = svc.controller.state
    reported = svc.public_state()["reported"]
    messages = list(svc.bus.messages)
    events = svc.storage.events()
    history = svc.storage.telemetry()
    delivered = Mock()
    svc.bus.subscribe(delivered)
    svc.storage.con.execute("CREATE TRIGGER fail BEFORE INSERT ON telemetry BEGIN SELECT RAISE(ABORT,'disk fault'); END")
    with pytest.raises((RuntimeError, sqlite3.Error)):
        svc.execute("cross_entry")
    assert svc.controller.state == svc.storage.load_state() == before
    assert svc.public_state()["reported"] == reported
    assert svc.storage.events() == events and svc.storage.telemetry() == history
    assert list(svc.bus.messages) == messages and not delivered.called
    svc.storage.con.execute("DROP TRIGGER fail")
    svc.close()
    svc = ParkingService(path)
    assert svc.controller.state == before
    result = svc.execute("cross_entry")
    assert result["seq"] == committed["seq"] + 1
    assert result["run_id"] == svc.storage.events()[0]["detail"]["run_id"] == before["run_id"]
    assert svc.storage.telemetry()[0]["payload"]["seq"] == result["seq"]
    svc.close()


@pytest.fixture
def mqtt(monkeypatch):
    client = Mock()
    module = SimpleNamespace(Client=lambda *a, **kw: client, CallbackAPIVersion=SimpleNamespace(VERSION2=2))
    monkeypatch.setitem(sys.modules, "paho", SimpleNamespace(mqtt=SimpleNamespace(client=module)))
    monkeypatch.setitem(sys.modules, "paho.mqtt", SimpleNamespace(client=module))
    monkeypatch.setitem(sys.modules, "paho.mqtt.client", module)
    service = ParkingService(":memory:")
    MQTTBridge(service, SimpleNamespace(call_soon_threadsafe=lambda fn, *args: fn(*args)))
    def send(topic="command", retained=False, **payload):
        client.on_message(client, None, SimpleNamespace(topic=BASE+"/cmd/"+topic,
                          retain=retained, payload=json.dumps(payload).encode()))
    yield client, service, send
    service.close()


def test_exact_subscription(mqtt):
    client, _, _ = mqtt
    client.on_connect(client, None, None, SimpleNamespace(is_failure=False), None)
    client.subscribe.assert_called_once_with(BASE+"/cmd/command", qos=1)


@pytest.mark.parametrize("topic", ["ack", "other"])
def test_response_is_not_input(mqtt, topic):
    client, svc, send = mqtt
    send(topic, action="arrive", command_id="c1")
    assert not svc.storage.events() and not client.publish.called


def test_duplicate_delivery(mqtt):
    client, svc, send = mqtt
    for _ in range(2):
        send(action="arrive", command_id="c1")
    a, b = [json.loads(c.args[1]) for c in client.publish.call_args_list]
    assert a == b and a["command_id"] == "c1" and a["accepted"]
    assert len(svc.storage.events()) == 1
    send(action="cross_entry", command_id="c1")
    assert not json.loads(client.publish.call_args.args[1])["accepted"]
    assert len(svc.storage.events()) == 1


@pytest.mark.parametrize("payload", [dict(action="reset"), dict(action="arrive", slot="P4"),
                                    dict(action="arrive"), dict(action="arrive", retained=True)])
def test_invalid_command(mqtt, payload):
    client, svc, send = mqtt
    if payload != {"action": "arrive"}:
        payload = dict(payload, command_id="c1")
    send(**payload)
    assert not svc.storage.events()


def test_both_gates_active():
    c = ParkingController()
    for action in ("arrive", "cross_entry", "clear_entry"):
        c.execute(action)
    c.execute("park", slot="P1")
    c.execute("leave", slot="P1")
    c.execute("arrive")
    assert c.state["entry"]["A"] and c.state["exit"]["A"]
    before = c.state["entry"]
    c.execute("cross_exit")
    c.execute("clear_exit")
    assert c.state["entry"] == before and c.state["exit"]["state"] == "CLOSED"
