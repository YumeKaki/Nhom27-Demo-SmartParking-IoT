from unittest.mock import Mock
from fastapi.testclient import TestClient
import app as api
from iot_core import device_wire

def test_default_fastapi_has_no_fsm_and_requires_verified_device(tmp_path,monkeypatch):
    monkeypatch.delenv('PARKING_MODE',raising=False)
    monkeypatch.setenv('MQTT_HISTORY_DB',str(tmp_path/'server.db'))
    monkeypatch.setattr(device_wire,'client',lambda _:Mock())
    monkeypatch.setattr(device_wire,'start',lambda _:None)
    with TestClient(api.app) as c:
        assert not hasattr(api.service,'controller')
        s=c.get('/api/state').json()
        assert s['transport']['kind']=='MQTT_DEVICE' and s['transport']['stale']
        assert c.post('/api/command',json={'action':'arrive'}).status_code==503
        assert len(c.get('/api/schema').json()['slots'])==6
