import time
from uuid import uuid4

import pytest

from iot_core.domain import DomainError, ParkingController
from iot_core.service import PersistenceError
from iot_core.wokwi_serial_adapter import DEVICE_ID, TELEMETRY_TOPIC, WokwiSerialAdapter


def report_frame(session_id, snapshot, result, kind="session_ready"):
    return {
        "message_type": kind,
        "device_id": DEVICE_ID,
        "session_id": session_id,
        "run_id": snapshot["run_id"],
        "seq": snapshot["seq"],
        "payload": {"snapshot": snapshot, "result": result},
    }


def verified_baseline(adapter, seq=0):
    controller = ParkingController()
    controller._state["seq"] = seq
    snapshot = controller.snapshot()
    snapshot["device_id"] = DEVICE_ID
    boot_id = str(uuid4())
    result = {
        "action": "boot",
        "accepted": True,
        "description": "Wokwi boot report",
        "run_id": snapshot["run_id"],
        "seq": snapshot["seq"],
    }
    adapter.connected = True
    adapter._write = lambda frame: None
    adapter._handle_frame({
        "message_type": "hello",
        "version": 1,
        "device_id": DEVICE_ID,
        "boot_id": boot_id,
        "run_id": snapshot["run_id"],
        "seq": snapshot["seq"],
    })
    session_id = adapter.session
    adapter._handle_frame(report_frame(session_id, snapshot, result))
    adapter._ping_ids.add("ping-id")
    adapter._handle_frame({
        "message_type": "pong",
        "device_id": DEVICE_ID,
        "ping_id": "ping-id",
    })
    return session_id


def test_new_boot_session_reconciles_lower_sequence_state(tmp_path):
    db_path = str(tmp_path / "server.db")
    adapter = WokwiSerialAdapter(db_path)
    try:
        verified_baseline(adapter, seq=6)
        previous_boot_id = adapter.boot_id
    finally:
        adapter.close()

    adapter = WokwiSerialAdapter(db_path)
    try:
        assert adapter.boot_id == previous_boot_id
        adapter.connected = True
        adapter._write = lambda frame: None
        rebooted = ParkingController()
        rebooted._state["run_id"] = str(uuid4())
        rebooted._state["seq"] = 4
        snapshot = rebooted.snapshot()
        snapshot["device_id"] = DEVICE_ID
        result = {
            "action": "boot",
            "accepted": True,
            "description": "Wokwi state after a new boot",
            "run_id": snapshot["run_id"],
            "seq": snapshot["seq"],
        }
        adapter._handle_frame({
            "message_type": "hello",
            "version": 1,
            "device_id": DEVICE_ID,
            "boot_id": str(uuid4()),
            "run_id": snapshot["run_id"],
            "seq": snapshot["seq"],
        })

        adapter._handle_frame(report_frame(adapter.session, snapshot, result))

        assert adapter.snap["seq"] == 4
        assert adapter.snap["run_id"] == snapshot["run_id"]
        assert adapter.storage.load_state()["run_id"] == snapshot["run_id"]
        assert adapter.report_session == adapter.session
        assert adapter.boot_id != previous_boot_id
    finally:
        adapter.close()


def test_new_boot_lower_sequence_telemetry_is_still_rejected(tmp_path):
    adapter = WokwiSerialAdapter(str(tmp_path / "server.db"))
    try:
        verified_baseline(adapter, seq=6)
        previous = adapter.snap
        adapter._handle_frame({
            "message_type": "hello",
            "version": 1,
            "device_id": DEVICE_ID,
            "boot_id": str(uuid4()),
            "run_id": str(uuid4()),
            "seq": 4,
        })
        stale = ParkingController().snapshot()
        stale["run_id"] = adapter._hello_run_id
        stale["seq"] = 4
        stale["device_id"] = DEVICE_ID
        event = {
            "action": "boot",
            "accepted": True,
            "description": "Unsolicited lower-sequence telemetry",
            "run_id": stale["run_id"],
            "seq": stale["seq"],
        }

        with pytest.raises(ValueError, match="Stale device report"):
            adapter._handle_frame(
                report_frame(adapter.session, stale, event, "telemetry")
            )

        assert adapter.snap is previous
    finally:
        adapter.close()


def test_offline_serial_device_never_returns_success(tmp_path):
    adapter = WokwiSerialAdapter(str(tmp_path / "server.db"))
    try:
        with pytest.raises(PersistenceError):
            adapter.execute_with_state("arrive")
        assert adapter.snap is None
    finally:
        adapter.close()


def test_ping_sends_host_wall_and_monotonic_clock_samples(tmp_path):
    adapter = WokwiSerialAdapter(str(tmp_path / "server.db"))
    try:
        sent = []
        adapter._write = sent.append
        before = time.monotonic()
        adapter._send_ping()
        after = time.monotonic()

        assert len(sent) == 1
        assert sent[0]["message_type"] == "ping"
        assert 1600000000 <= sent[0]["host_time_unix"] <= time.time()
        assert before <= sent[0]["host_monotonic"] <= after
    finally:
        adapter.close()


def test_dashboard_command_requires_matching_report_and_ack(tmp_path):
    adapter = WokwiSerialAdapter(str(tmp_path / "server.db"))
    try:
        session_id = verified_baseline(adapter)

        def fake_write(frame):
            assert frame["message_type"] == "command"
            assert frame["issued_at"] < frame["expires"]
            assert frame["expires"] - frame["issued_at"] == pytest.approx(
                adapter.command_timeout
            )
            assert frame["issued_monotonic"] <= time.monotonic()
            command = frame
            controller = ParkingController()
            controller._state["run_id"] = frame["run_id"]
            controller._state["seq"] = frame["seq"]
            result = controller.execute(command["payload"]["action"])
            snapshot = controller.snapshot()
            snapshot["device_id"] = DEVICE_ID
            result.update(command_id=command["command_id"], run_id=snapshot["run_id"])
            adapter._handle_frame(report_frame(session_id, snapshot, result, "telemetry"))
            adapter._handle_frame({
                "message_type": "ack",
                "device_id": DEVICE_ID,
                "session_id": session_id,
                "command_id": command["command_id"],
                "status": "executed",
                "run_id": snapshot["run_id"],
                "seq": snapshot["seq"],
            })

        adapter._write = fake_write
        response = adapter.execute_with_state("arrive")
        assert response["ack"]["status"] == "executed"
        assert response["result"]["action"] == "arrive"
        assert response["state"]["physical"]["entry"]["state"] == "OPEN"
        assert adapter.storage.telemetry()[0]["topic"] == TELEMETRY_TOPIC
    finally:
        adapter.close()


def test_clock_rejection_keeps_public_reason_and_records_diagnostic(tmp_path):
    adapter = WokwiSerialAdapter(str(tmp_path / "server.db"))
    try:
        session_id = verified_baseline(adapter)

        def reject_with_clock_skew(frame):
            adapter._handle_frame({
                "message_type": "ack",
                "device_id": DEVICE_ID,
                "session_id": session_id,
                "command_id": frame["command_id"],
                "status": "rejected",
                "reason": "COMMAND_EXPIRED_OR_CLOCK_UNAVAILABLE",
                "diagnostic_code": "CLOCK_SKEW",
                "issued_at": frame["issued_at"],
                "expires": frame["expires"],
                "observed_device_time_unix": frame["issued_at"] - 222,
                "clock_synced": True,
                "run_id": frame["run_id"],
                "seq": frame["seq"],
            })

        adapter._write = reject_with_clock_skew
        with pytest.raises(DomainError, match="COMMAND_EXPIRED_OR_CLOCK_UNAVAILABLE"):
            adapter.execute_with_state("arrive")

        ack_log = adapter.messages[0]
        assert ack_log["payload"]["diagnostic_code"] == "CLOCK_SKEW"
        assert ack_log["payload"]["expires"] > ack_log["payload"]["issued_at"]
        assert ack_log["payload"]["clock_synced"] is True
    finally:
        adapter.close()


def test_expired_command_rejection_does_not_change_state(tmp_path):
    adapter = WokwiSerialAdapter(str(tmp_path / "server.db"))
    try:
        session_id = verified_baseline(adapter)
        starting_seq = adapter.snap["seq"]

        def reject_expired(frame):
            adapter._handle_frame({
                "message_type": "ack",
                "device_id": DEVICE_ID,
                "session_id": session_id,
                "command_id": frame["command_id"],
                "status": "rejected",
                "reason": "COMMAND_EXPIRED_OR_CLOCK_UNAVAILABLE",
                "diagnostic_code": "COMMAND_EXPIRED",
                "issued_at": frame["issued_at"],
                "expires": frame["expires"],
                "observed_device_time_unix": frame["expires"] + 1,
                "clock_synced": True,
                "run_id": frame["run_id"],
                "seq": frame["seq"],
            })

        adapter._write = reject_expired
        with pytest.raises(DomainError, match="COMMAND_EXPIRED_OR_CLOCK_UNAVAILABLE"):
            adapter.execute_with_state("arrive")

        assert adapter.snap["seq"] == starting_seq
        assert adapter.messages[0]["payload"]["diagnostic_code"] == "COMMAND_EXPIRED"
    finally:
        adapter.close()


def test_duplicate_ack_without_report_does_not_complete_command(tmp_path):
    adapter = WokwiSerialAdapter(str(tmp_path / "server.db"), command_timeout=0.03)
    try:
        session_id = verified_baseline(adapter)
        starting_seq = adapter.snap["seq"]

        def duplicate_ack(frame):
            adapter._handle_frame({
                "message_type": "ack",
                "device_id": DEVICE_ID,
                "session_id": session_id,
                "command_id": frame["command_id"],
                "status": "duplicate",
                "run_id": frame["run_id"],
                "seq": frame["seq"] + 1,
            })

        adapter._write = duplicate_ack
        with pytest.raises(TimeoutError):
            adapter.execute_with_state("arrive")

        assert adapter.snap["seq"] == starting_seq
        assert adapter.pending is None
    finally:
        adapter.close()


def test_wrong_ack_id_does_not_complete_command(tmp_path):
    adapter = WokwiSerialAdapter(str(tmp_path / "server.db"), command_timeout=0.03)
    try:
        session_id = verified_baseline(adapter)

        def wrong_ack(frame):
            controller = ParkingController()
            controller._state["run_id"] = frame["run_id"]
            controller._state["seq"] = frame["seq"]
            result = controller.execute(frame["payload"]["action"])
            snapshot = controller.snapshot()
            snapshot["device_id"] = DEVICE_ID
            result.update(command_id=frame["command_id"], run_id=snapshot["run_id"])
            adapter._handle_frame(report_frame(session_id, snapshot, result, "telemetry"))
            adapter._handle_frame({
                "message_type": "ack",
                "device_id": DEVICE_ID,
                "session_id": session_id,
                "command_id": str(uuid4()),
                "status": "executed",
                "run_id": snapshot["run_id"],
                "seq": snapshot["seq"],
            })

        adapter._write = wrong_ack
        with pytest.raises(TimeoutError):
            adapter.execute_with_state("arrive")
        assert adapter.snap["seq"] == 1
        assert adapter.pending is None
    finally:
        adapter.close()


def test_stale_report_is_rejected_without_replacing_committed_snapshot(tmp_path):
    adapter = WokwiSerialAdapter(str(tmp_path / "server.db"))
    try:
        session_id = verified_baseline(adapter)
        original = adapter.snap
        stale = ParkingController().snapshot()
        stale["device_id"] = DEVICE_ID
        event = {
            "action": "boot",
            "accepted": True,
            "description": "stale report",
            "run_id": stale["run_id"],
            "seq": stale["seq"],
        }
        with pytest.raises(ValueError, match="Stale device report"):
            adapter._handle_frame(report_frame(session_id, stale, event, "telemetry"))
        assert adapter.snap is original
    finally:
        adapter.close()


def test_public_gpio_diagnostic_requires_verified_pong_and_live_session(tmp_path):
    adapter = WokwiSerialAdapter(str(tmp_path / "server.db"))
    names = ("IR_P1", "IR_P2", "IR_P3", "IR_P4", "IR_P5", "IR_P6",
             "IN_A", "IN_B", "OUT_A", "OUT_B")
    try:
        session = verified_baseline(adapter)
        first = adapter.public_state()["transport"]
        assert first["gpio"] is None
        assert first["network_online"] is True
        raw = {name: 0 for name in names}
        raw["IR_P2"] = 1
        sample = {"message_type": "pong", "device_id": DEVICE_ID,
                  "ping_id": "valid-pong", "session_id": session,
                  "boot_id": adapter.boot_id, "run_id": adapter.snap["run_id"],
                  "seq": adapter.snap["seq"], "gpio_raw": raw,
                  "gpio_debounced": raw, "input_baseline_ready": True,
                  "oled": {"ready": False, "i2c_found": True}}
        adapter._ping_ids.add("valid-pong")
        adapter._handle_frame(sample)
        state = adapter.public_state()["transport"]
        assert state["gpio"]["raw"]["IR_P2"] == 1
        assert state["gpio"]["seq"] == adapter.snap["seq"]
        assert state["gpio"]["fresh"] is True
        assert state["gpio"]["oled"]["ready"] is False
        assert state["revision"] > first["revision"]
        assert state["stream_id"] == first["stream_id"]
        assert adapter.snap["sensors"]["IR_P2"] != 1  # Read-only diagnostic.
        # An unsolicited frame cannot forge new GPIO evidence.
        spoofed = {**sample, "ping_id": "not-sent", "gpio_raw": dict(raw)}
        spoofed["gpio_raw"]["IR_P2"] = 0
        adapter._handle_frame(spoofed)
        assert adapter.public_state()["transport"]["gpio"]["raw"]["IR_P2"] == 1
        # New session invalidates all previously verified GPIO samples.
        adapter._handle_frame({"message_type": "hello", "version": 1,
                               "device_id": DEVICE_ID, "boot_id": str(uuid4()),
                               "run_id": adapter.snap["run_id"], "seq": adapter.snap["seq"]})
        assert adapter.public_state()["transport"]["gpio"] is None
    finally:
        adapter.close()


def test_malformed_gpio_pong_does_not_forge_sensor_state(tmp_path):
    adapter = WokwiSerialAdapter(str(tmp_path / "server.db"))
    try:
        session = verified_baseline(adapter)
        adapter._ping_ids.add("fresh-ping")
        adapter._handle_frame({"message_type": "pong", "device_id": DEVICE_ID,
                               "ping_id": "fresh-ping", "session_id": session,
                               "boot_id": adapter.boot_id, "run_id": adapter.snap["run_id"],
                               "seq": adapter.snap["seq"], "gpio_raw": {"IR_P2": True},
                               "gpio_debounced": {"IR_P2": 1},
                               "input_baseline_ready": True})
        assert adapter.public_state()["transport"]["gpio"] is None
    finally:
        adapter.close()
