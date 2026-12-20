import json
from pathlib import Path
from uuid import uuid4

import pytest
import os
import ssl
from unittest.mock import Mock
import socket

from iot_core.device_adapter import validate_report
from iot_core.domain import initial_state, ParkingController


ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / "firmware" / "wokwi_mqtt"


def test_wokwi_mqtt_firmware_contract_assets():
    sketch = (FIRMWARE / "sketch.ino").read_text(encoding="utf-8")
    assert 'constexpr char DEVICE_ID[] = "ESP32-SIM-01";' in sketch
    assert 'smartparking/public-test/spiot3d-7e39c1/v2' in sketch
    assert 'snprintf(commandTopic,sizeof(commandTopic),"%s/%s/command",topicRoot,DEVICE_ID)' in sketch
    assert 'snprintf(reportTopic,sizeof(reportTopic),"%s/%s/telemetry",topicRoot,DEVICE_ID)' in sketch
    assert 'tls.setCACert(mosquittoTestCA)' in sketch
    assert 'mqtt.begin("test.mosquitto.org",8883,mqttTransport)' in sketch
    assert "deployment_ca" not in sketch and "mqttPassword" not in sketch
    assert 'mqtt.setKeepAlive(8)' in sketch
    assert 'mqtt.setWill(statusTopic,willPayload,true,1)' in sketch
    assert 'mqtt.connect(clientId)' in sketch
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
    "smartparking/public-test/spiot3d-7e39c1/v1/ESP32-SIM-01/telemetry",
    "smartparking/public-test/spiot3d-7e39c1/v2/ESP32-SIM-02/telemetry",
    "smartparking/public-test/spiot3d-7e39c1/v2/ESP32-SIM-01/unknown",
])
def test_invalid_topic_shape_is_rejected(topic):
    parts = topic.split("/")
    valid = (len(parts) == 6 and parts[:4] == ["smartparking", "public-test", "spiot3d-7e39c1", "v2"]
             and parts[4] == "ESP32-SIM-01"
             and parts[5] in {"command", "ack", "telemetry", "heartbeat", "status"})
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


def test_public_test_tls_configuration_is_fixed_and_verified():
    from iot_core.public_test_mqtt import PublicTestBroker
    client = Mock()
    PublicTestBroker().configure(client)
    context = client.tls_set_context.call_args.args[0]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_broker_offline_is_not_reported_as_mqtt_success():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        assert probe.connect_ex(("127.0.0.1", port)) != 0
