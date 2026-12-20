import sqlite3
from unittest.mock import Mock

import pytest

from iot_core.domain import ParkingController, DomainError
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
