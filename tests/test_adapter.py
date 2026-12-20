import json
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import Mock

import pytest
from tools.simulators.device_simulator import Device
from iot_core import device_wire as w
from iot_core.device_adapter import DeviceAdapter
from iot_core.domain import ParkingController, initial_state
from iot_core.service import PersistenceError
from iot_core.storage import Storage


def test_inspector_retains_trace_beyond_raw_window(tmp_path, monkeypatch):
    monkeypatch.setattr(w, "client", lambda _: Mock())
    adapter = DeviceAdapter(str(tmp_path/"server.db"))
    try:
        for i in range(20):
            cid = str(uuid4())
            adapter._log(w.COMMAND, dict(command_id=cid, seq=i), "PUB")
            adapter._log(w.ACK, dict(command_id=cid, seq=i+1), "SUB")
        for i in range(40):
            adapter._log(w.BEAT, dict(n=i), "SUB")
        messages = adapter.public_state()["topic_messages"]
        assert [m["payload"]["n"] for m in messages[:32]] == list(range(39,7,-1))
        assert len(messages[32:]) == 32
        for ack, command in zip(messages[32::2], messages[33::2]):
            assert (command["topic"], ack["topic"]) == (w.COMMAND, w.ACK)
            assert ack["payload"]["command_id"] == command["payload"]["command_id"]
            assert ack["payload"]["seq"] == command["payload"]["seq"] + 1
    finally:
        adapter.close()


def test_report_requires_live_session_and_commit(tmp_path, monkeypatch):
    monkeypatch.setattr(w,"client",lambda _:Mock())
    a = DeviceAdapter(str(tmp_path/"server.db"))
    d = Device(str(tmp_path/"device.db"))
    a.connected = True
    def deliver(topic,obj,retained=False):
        a._message(None,None,SimpleNamespace(topic=topic,payload=json.dumps(obj).encode(),
                                             qos=1,retain=retained))
    deliver(w.REPORT, d.report(),True)
    with pytest.raises(PersistenceError):
        a.execute_with_state("arrive")
    deliver(w.BEAT,dict(session=str(uuid4())))
    assert a.public_state()["transport"]["stale"]
    deliver(w.BEAT,dict(session=d.session))
    assert a.public_state()["transport"]["stale"]
    deliver(w.REPORT,d.report())
    assert not a.public_state()["transport"]["stale"]
    assert len(a.storage.events())==1
    invalid=d.report()
    invalid["snapshot"]["sensors"]={}
    deliver(w.REPORT,invalid)
    assert a.snap["sensors"]==d.report()["snapshot"]["sensors"]
    conflicting=d.report()
    conflicting["snapshot"]["counts"]["reserved"]=2
    deliver(w.REPORT,conflicting)
    assert a.snap["counts"]==a.storage.load_state()["counts"]
    a.close()
    d.db.close()


def test_published_without_ack_is_not_success(tmp_path, monkeypatch):
    import time
    monkeypatch.setattr(w,"client",lambda _:Mock())
    a = DeviceAdapter(str(tmp_path/"server.db"))
    d = Device(str(tmp_path/"device.db"))
    a.snap=d.report()["snapshot"]
    a.connected=True
    a.session=a.report_session=d.session
    a.beat_time=a.report_time=time.monotonic()
    def report_only(client,topic,data):
        d.apply(w.Envelope(**data))
        a._message(None,None,SimpleNamespace(topic=w.REPORT,payload=json.dumps(d.report()).encode(),
                                             retain=False,qos=1))
        return SimpleNamespace(rc=0)
    monkeypatch.setattr(w,"send",report_only)
    with pytest.raises(TimeoutError):
        a.execute_with_state("arrive")
    assert a.snap["seq"]==1 and a.pending is None
    a.close()
    d.db.close()


def test_same_session_reset_requires_correlated_command(tmp_path, monkeypatch):
    monkeypatch.setattr(w, "client", lambda _: Mock())
    adapter = DeviceAdapter(str(tmp_path / "server.db"))
    device = Device(str(tmp_path / "device.db"))

    def deliver(topic, payload):
        adapter._message(None, None, SimpleNamespace(
            topic=topic, payload=json.dumps(payload).encode(), retain=False, qos=1,
        ))

    def complete_reset(client, topic, request):
        ack = device.apply(w.Envelope(**request))
        report = device.report()
        unrelated = {**report, "result": {**report["result"], "command_id": str(uuid4())}}
        deliver(w.REPORT, unrelated)
        assert adapter.snap["run_id"] == request["run_id"]
        deliver(w.REPORT, report)
        deliver(w.ACK, {**ack, "session": device.session})
        return SimpleNamespace(rc=0)

    try:
        adapter.connected = True
        deliver(w.BEAT, {"session": device.session})
        deliver(w.REPORT, device.report())
        baseline = adapter.public_state()
        monkeypatch.setattr(w, "send", complete_reset)
        response = adapter.execute_with_state("reset")
        snapshot = response["state"]["physical"]
        assert snapshot["run_id"] != baseline["physical"]["run_id"]
        assert snapshot["seq"] == baseline["physical"]["seq"] + 1
        assert response["ack"]["command_id"] == response["result"]["command_id"]
        assert response["state"]["transport"]["revision"] > baseline["transport"]["revision"]
        assert adapter.storage.load_state() == snapshot
    finally:
        adapter.close()
        device.db.close()


def test_python_to_wokwi_and_device_restart_accepts_new_runs_once(tmp_path, monkeypatch):
    monkeypatch.setattr(w, "client", lambda _: Mock())
    db_path = tmp_path / "server.db"

    def controller_with_slots(slots, seq=None):
        controller = ParkingController(initial_state())
        last = None
        for slot in slots:
            last = controller.observe_sensor("IR_" + slot, True)
        if seq is not None:
            state = controller.state
            state["seq"] = seq
            controller = ParkingController(state)
        return controller, last

    def report(controller, session, last=None):
        snapshot = controller.snapshot()
        result = dict(last or {
            "action": "boot",
            "accepted": True,
            "description": "device boot",
            "seq": snapshot["seq"],
        })
        result.update(run_id=snapshot["run_id"], seq=snapshot["seq"])
        return {"session": session, "snapshot": snapshot, "result": result}

    def deliver(adapter, topic, obj, retained=False):
        adapter._message(
            None,
            None,
            SimpleNamespace(
                topic=topic,
                payload=json.dumps(obj).encode(),
                qos=1,
                retain=retained,
            ),
        )

    python_controller, _ = controller_with_slots(("P2", "P3", "P4", "P5", "P6"), seq=30)
    python_session = str(uuid4())
    python_report = report(python_controller, python_session)
    seed = Storage(str(db_path))
    seed.save(
        python_report["snapshot"],
        python_report["result"],
        (w.REPORT, python_report["snapshot"]),
    )
    seed.close()

    adapter = DeviceAdapter(str(db_path))
    try:
        adapter.connected = True
        deliver(adapter, w.BEAT, {"session": python_session})
        deliver(adapter, w.REPORT, python_report)
        assert adapter.snap["seq"] == 30

        wokwi_controller, wokwi_last = controller_with_slots(("P1", "P3", "P4", "P5", "P6"))
        wokwi_session = str(uuid4())
        wokwi_report = report(wokwi_controller, wokwi_session, wokwi_last)
        deliver(adapter, w.BEAT, {"session": wokwi_session})
        assert adapter.public_state()["transport"]["stale"]
        deliver(adapter, w.REPORT, wokwi_report)
        assert adapter.snap["run_id"] == wokwi_report["snapshot"]["run_id"]
        assert adapter.snap["seq"] == 5
        assert adapter.snap["slots"] == {
            "P1": "CAR-001",
            "P2": None,
            "P3": "CAR-002",
            "P4": "CAR-003",
            "P5": "CAR-004",
            "P6": "CAR-005",
        }
        assert not adapter.public_state()["transport"]["stale"]
        telemetry_count = len(adapter.storage.telemetry(500))

        deliver(adapter, w.REPORT, wokwi_report)
        assert len(adapter.storage.telemetry(500)) == telemetry_count
        deliver(adapter, w.REPORT, python_report)
        assert adapter.snap["run_id"] == wokwi_report["snapshot"]["run_id"]
        assert len(adapter.storage.telemetry(500)) == telemetry_count

        restarted_controller = ParkingController(initial_state())
        restart_session = str(uuid4())
        old_same_run_report = report(restarted_controller, restart_session)
        restart_last = restarted_controller.observe_sensor("IR_P1", True)
        restart_report = report(restarted_controller, restart_session, restart_last)
        deliver(adapter, w.BEAT, {"session": restart_session})
        deliver(adapter, w.REPORT, restart_report)
        assert adapter.snap["run_id"] == restart_report["snapshot"]["run_id"]
        assert adapter.snap["seq"] == 1
        assert adapter.snap["slots"]["P1"] == "CAR-001"
        assert adapter.snap["slots"]["P2"] is None
        telemetry_count = len(adapter.storage.telemetry(500))

        deliver(adapter, w.REPORT, old_same_run_report)
        deliver(adapter, w.REPORT, wokwi_report)
        deliver(adapter, w.BEAT, {"session": wokwi_session})
        deliver(adapter, w.REPORT, wokwi_report)
        deliver(adapter, w.STATUS, {"session": wokwi_session, "online": False})
        assert adapter.session == restart_session
        assert not adapter.public_state()["transport"]["stale"]
        assert adapter.snap["run_id"] == restart_report["snapshot"]["run_id"]
        assert adapter.snap["seq"] == 1
        assert len(adapter.storage.telemetry(500)) == telemetry_count
        persisted = adapter.storage.load_state()
        assert persisted["run_id"] == restart_report["snapshot"]["run_id"]
        assert persisted["slots"] == adapter.snap["slots"]

        adapter._disconnect()
        adapter.connected = True
        deliver(adapter, w.BEAT, {"session": restart_session})
        deliver(adapter, w.REPORT, restart_report)
        assert not adapter.public_state()["transport"]["stale"]
        deliver(adapter, w.STATUS, {"session": restart_session, "online": False})
        deliver(adapter, w.BEAT, {"session": restart_session})
        deliver(adapter, w.REPORT, restart_report)
        assert adapter.public_state()["transport"]["stale"]
        assert len(adapter.storage.telemetry(500)) == telemetry_count
    finally:
        adapter.close()
