import time
from uuid import uuid4

import pytest

from tools.simulators.device_simulator import Device
from iot_core.device_wire import Envelope
from iot_core.domain import DomainError


def test_device_receipt_and_fences(tmp_path):
    path = str(tmp_path/"device.db")
    d = Device(path)
    fields = dict(action="arrive", session=d.session, run_id=d.fsm.state["run_id"],
                  seq=0, expires=time.time()+8, command_id=str(uuid4()))
    cmd = Envelope(**fields)
    assert d.apply(cmd)["status"] == "executed"
    assert d.apply(cmd)["status"] == "duplicate"
    assert d.report()["snapshot"]["counts"]["reserved"] == 1
    with pytest.raises(DomainError, match="CONFLICT"):
        d.apply(Envelope(**{**fields,"action":"reset"}))
    with pytest.raises(ValueError):
        Envelope(**{**fields,"slot":"P4"})
    d.db.close()
    d = Device(path)
    assert d.report()["snapshot"]["seq"] == 1
    with pytest.raises(DomainError, match="STALE"):
        d.apply(cmd)
    d.db.close()
