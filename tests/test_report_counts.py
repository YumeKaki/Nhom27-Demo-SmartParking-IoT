import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from tools.simulators.device_simulator import Device
from iot_core import device_wire as wire
from iot_core.device_adapter import DeviceAdapter


@pytest.mark.parametrize("field",["occupied","reserved","capacity","available","admittable","physically_free"])
def test_inconsistent_counts_at_new_seq_never_reach_historian(tmp_path,monkeypatch,field):
    monkeypatch.setattr(wire,"client",lambda _:Mock())
    a=DeviceAdapter(str(tmp_path/"backend.db"))
    d=Device(str(tmp_path/"device.db"))
    try:
        def deliver(topic,payload):
            a._message(None,None,SimpleNamespace(topic=topic,payload=json.dumps(payload).encode(),retain=False,qos=1))
        report=d.report()
        deliver(wire.BEAT,{"session":report["session"]})
        deliver(wire.REPORT,report)
        before=a.storage.load_state()
        invalid=d.report()
        invalid["snapshot"]["seq"]=invalid["result"]["seq"]=1
        invalid["snapshot"]["counts"][field]+=1
        deliver(wire.REPORT,invalid)
        assert a.storage.load_state()==before==a.snap
        assert len(a.storage.events())==len(a.storage.telemetry())==1
    finally:
        a.close()
        d.db.close()
