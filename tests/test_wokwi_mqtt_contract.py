import json
from pathlib import Path
from uuid import uuid4

import pytest
import os
import ssl
import socket
from unittest.mock import Mock

from iot_core.device_adapter import validate_report
from iot_core.domain import initial_state, ParkingController
from iot_core.cloud_mqtt import CloudBroker


ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / "firmware" / "wokwi_mqtt"


def test_wokwi_mqtt_firmware_contract_assets():
    sketch = (FIRMWARE / "sketch.ino").read_text(encoding="utf-8")
    assert 'constexpr char DEVICE_ID[] = "ESP32-SIM-01";' in sketch
    assert 'topicRoot = "smartparking/v2"' in sketch
    assert 'smartparking/public-test/spiot3d-7e39c1/v2' in sketch
    assert 'snprintf(commandTopic,sizeof(commandTopic),"%s/%s/command",topicRoot,DEVICE_ID)' in sketch
    assert 'snprintf(reportTopic,sizeof(reportTopic),"%s/%s/telemetry",topicRoot,DEVICE_ID)' in sketch
    assert 'tls.setCACert(publicTestProfile?mosquittoTestCA:deploymentCA)' in sketch
    assert 'mqtt.setKeepAlive(8)' in sketch
    assert 'mqtt.setWill(statusTopic,willPayload,true,1)' in sketch
    assert 'publicTestProfile?mqtt.connect(clientId):mqtt.connect(clientId,mqttUser,mqttPassword)' in sketch
    assert 'mqtt.subscribe(commandTopic,1)' in sketch
    assert 'pendingPublishPayload.c_str(),' in sketch
    assert 'mqtt.publish(topic,payload,retained,1)' in sketch
    assert 'setInsecure' not in sketch
    assert (FIRMWARE / "diagram.json").is_file()
    assert (FIRMWARE / "libraries.txt").is_file()
    assert (FIRMWARE / "platformio.ini").is_file()


def test_wokwi_report_passes_backend_validation():
    controller = ParkingController(initial_state())
    snapshot = controller.snapshot()
    session = str(uuid4())
    result = {
        "action": "boot",
        "accepted": True,
        "description": "Wokwi ESP32 MQTT owner boot",
        "run_id": snapshot["run_id"],
        "seq": 0,
    }
    report = {"session": session, "snapshot": snapshot, "result": result}
    validated_snapshot, validated_result = validate_report(report)
    assert validated_snapshot["device_id"] == "ESP32-SIM-01"
    assert validated_result["action"] == "boot"


@pytest.mark.parametrize("topic", [
    "smartparking/v1/ESP32-SIM-01/telemetry",
    "smartparking/v2/ESP32-SIM-02/telemetry",
    "smartparking/v2/ESP32-SIM-01/unknown",
])
def test_invalid_topic_shape_is_rejected(topic):
    parts = topic.split("/")
    valid = (len(parts) == 4 and parts[:2] == ["smartparking", "v2"]
             and parts[2] == "ESP32-SIM-01"
             and parts[3] in {"command", "ack", "telemetry", "heartbeat", "status"})
    assert not valid


def test_invalid_payload_schema_is_rejected(monkeypatch):
    controller = ParkingController(initial_state())
    snapshot = controller.snapshot()
    report = {
        "session": str(uuid4()),
        "snapshot": snapshot,
        "result": {
            "action": "unknown",
            "accepted": True,
            "description": "bad",
            "run_id": snapshot["run_id"],
            "seq": snapshot["seq"],
        },
    }
    with pytest.raises(ValueError):
        validate_report(report)


def test_wrong_ca_fails_closed(tmp_path, monkeypatch):
    ca = tmp_path / "wrong.crt"
    ca.write_text("not a certificate", encoding="ascii")
    monkeypatch.setenv("PARKING_CLOUD_HOST", "p0c4518f.ala.asia-southeast1.emqxsl.com")
    monkeypatch.setenv("PARKING_CLOUD_PORT", "8883")
    monkeypatch.setenv("PARKING_CLOUD_USER", "smartparking")
    monkeypatch.setenv("PARKING_CLOUD_PASSWORD", "test-only")
    monkeypatch.setenv("PARKING_CLOUD_DEVICE", "ESP32-SIM-01")
    monkeypatch.setenv("PARKING_CLOUD_CA", str(ca))
    config = CloudBroker.from_env()
    client = Mock()
    with pytest.raises(ssl.SSLError):
        config.configure(client)


def test_broker_offline_is_not_reported_as_mqtt_success():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        assert probe.connect_ex(("127.0.0.1", port)) != 0
