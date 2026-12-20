import os
os.environ['PARKING_DB']=':memory:'
from fastapi.testclient import TestClient
import pytest
from app import app

@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_http_conflict_preserves_seq(client):
    if True:
        client.post('/api/command',json={'action':'reset'})
        before=client.get('/api/state').json()['physical']['seq']
        r=client.post('/api/command',json={'action':'clear_entry'})
        assert r.status_code==409
        assert client.get('/api/state').json()['physical']['seq']==before
        assert client.get('/api/schema').status_code==200
        assert client.get('/').status_code==200


def test_http_full_sequence(client):
    if True:
        client.post('/api/command',json={'action':'reset'})
        for a in ['arrive','cross_entry','clear_entry']:
            assert client.post('/api/command',json={'action':a}).status_code==200
        assert client.post('/api/command',json={'action':'park','slot':'P2'}).status_code==200
        state=client.get('/api/state').json()
        assert state['physical']['counts']['occupied']==1
        assert state['reported']['slots']['P2'] is not None
        assert client.get('/api/events').json()
        assert client.get('/api/telemetry').json()


def test_websocket_receives_cross_client_state(client):
    client.post('/api/command',json={'action':'reset'})
    with client.websocket_connect('/ws') as ws:
        opening=ws.receive_json()
        assert opening['type']=='state'
        r=client.post('/api/command',json={'action':'arrive'})
        assert r.status_code==200
        event=ws.receive_json()
        assert event['type']=='state'
        assert event['data']['physical']['entry']['A'] is True
        assert event['data']['physical']['counts']['reserved']==1


def test_control_token_optional_guard(client, monkeypatch):
    monkeypatch.setenv('PARKING_DEMO_TOKEN','local-test-token')
    r=client.post('/api/command',json={'action':'reset'})
    assert r.status_code==401
    r=client.post('/api/command',headers={'X-Demo-Token':'local-test-token'},json={'action':'reset'})
    assert r.status_code==200
    monkeypatch.delenv('PARKING_DEMO_TOKEN')
