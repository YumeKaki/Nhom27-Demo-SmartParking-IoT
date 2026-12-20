import ssl
import re
import json
import pytest
from pathlib import Path

from iot_core.public_test_mqtt import PublicTestBroker, mqtt_profile
from iot_core.device_wire import client


def test_public_test_profile_is_tls_only(monkeypatch):
    monkeypatch.setenv("PARKING_MQTT_PROFILE", "public-test")
    assert mqtt_profile() == "public-test"
    cfg = PublicTestBroker()
    assert cfg.host == "test.mosquitto.org" and cfg.port == 8883
    class Client:
        def tls_set_context(self, context):
            self.context = context
    client = Client()
    cfg.configure(client)
    context = client.context
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname
    assert context.minimum_version == ssl.TLSVersion.TLSv1_2


@pytest.mark.parametrize("profile", ["public", "cloud", "local"])
def test_unknown_profile_fails_closed(monkeypatch, profile):
    monkeypatch.setenv("PARKING_MQTT_PROFILE", profile)
    try:
        mqtt_profile()
    except ValueError as exc:
        assert "public-test" in str(exc)
    else:
        raise AssertionError("unknown profile was accepted")


def test_public_test_client_id_is_project_scoped_and_unique(monkeypatch):
    monkeypatch.setenv("PARKING_MQTT_PROFILE", "public-test")
    first = client("backend")
    second = client("backend")
    ids = (first._client_id.decode(), second._client_id.decode())
    assert ids[0] != ids[1]
    assert all(re.fullmatch(r"spiot3d-7e39c1-backend-[0-9a-f]{8}", value) for value in ids)


def test_node_red_public_test_flow_is_portable_tls_and_anonymous():
    root = Path(__file__).resolve().parents[1]
    flow = json.loads((root / "integrations/node-red-v2-public-test.json").read_text(encoding="utf-8"))
    broker = next(n for n in flow if n.get("type") == "mqtt-broker")
    tls = next(n for n in flow if n.get("type") == "tls-config")
    assert broker["broker"] == "test.mosquitto.org" and broker["port"] == "8883"
    assert broker["usetls"] is True and broker["tls"] == tls["id"]
    assert broker.get("user") in (None, "") and broker.get("password") in (None, "")
    assert tls["verifyservercert"] is True and "BEGIN CERTIFICATE" in tls["ca"]
    assert tls["ca"].strip() == (root / "integrations/mosquitto.org.crt").read_text(encoding="ascii").strip()
    assert not re.search(r"(?i)(?:[A-Z]:\\|/home/|/Users/)", tls["ca"])
