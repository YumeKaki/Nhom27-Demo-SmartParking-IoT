import pytest
from iot_core.service import ParkingService
from iot_core.bus import BASE


def test_pubsub_historian_reboot(tmp_path):
    db=str(tmp_path/'parking.sqlite3')
    svc=ParkingService(db)
    svc.execute('arrive')
    assert svc.public_state()['physical']['counts']['reserved']==1
    msgs=svc.public_state()['topic_messages']
    assert any(m['topic']==BASE+'/esp32/telemetry' for m in msgs)
    assert svc.storage.events(10)[0]['action']=='arrive'
    svc.execute('network_off')
    last=svc.public_state()['reported']['seq']
    svc.execute('cross_entry')
    assert svc.public_state()['reported']['seq']==last
    assert svc.public_state()['physical']['seq']>last
    assert svc.public_state()['transport']['stale']
    svc.execute('network_on')
    assert svc.public_state()['reported']['seq']==svc.public_state()['physical']['seq']
    svc.close()
    restore=ParkingService(db)
    assert restore.public_state()['physical']['entry']['B']
    restore.close()
