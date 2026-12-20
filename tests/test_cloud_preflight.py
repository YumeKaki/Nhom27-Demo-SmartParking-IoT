import json
import queue
from unittest.mock import Mock
import pytest

from cloud_smoke import exchange
from iot_core.cloud_mqtt import CloudBroker, cloud_mode
from iot_core import device_wire


def test_profile_fails_closed(monkeypatch):
    monkeypatch.setenv("PARKING_MQTT_PROFILE","cluod")
    with pytest.raises(ValueError):
        cloud_mode()
    monkeypatch.setenv("PARKING_MQTT_PROFILE","local")
    monkeypatch.setenv("MQTT_HOST","unexpected.example")
    with pytest.raises(ValueError,match="loopback"):
        device_wire.start(Mock())
    monkeypatch.setenv("PARKING_MQTT_PROFILE","cloud")
    monkeypatch.delenv("PARKING_CLOUD_HOST",raising=False)
    with pytest.raises(ValueError,match="PARKING_CLOUD_HOST"):
        device_wire.client("backend")


@pytest.mark.parametrize("host",["127.0.0.1","host/path","mqtts://broker.example","broker.*"])
def test_cloud_hostname_input(monkeypatch,host):
    monkeypatch.setenv("PARKING_CLOUD_HOST",host)
    with pytest.raises(ValueError,match="hostname"):
        CloudBroker.from_env()


def test_exchange_requires_live_correlated_device():
    q = queue.Queue()
    base = "smartparking/probe/demo"
    def put(suffix,body,retained=False):
        q.put(("packet",(base+suffix,json.dumps(body).encode(),retained)))
    boot = "a"*16
    put("/ready",dict(v=1,boot=boot),True)
    put("/reply",dict(v=1,boot=boot,id="0"*16))
    put("/ready",dict(v=1,boot=boot))
    client = Mock()
    def publish(topic, packet, qos, retain):
        assert topic == base+"/challenge" and qos == 1 and not retain
        body = json.loads(packet)
        put("/reply",dict(body,boot="b"*16))
        put("/reply",body,True)
        put("/reply",body)
        return Mock(rc=0)
    client.publish.side_effect = publish
    exchange(client,q,base,1)
    client.publish.assert_called_once()
    put("/ready",dict(v=1,boot=boot),True)
    with pytest.raises(TimeoutError):
        exchange(client,q,base,0.01)
