from uuid import uuid4

import pytest

from iot_core.device_wire import Envelope
from iot_core.wokwi_serial_adapter import DEMO_COMMANDS, SerialEnvelope


def packet(action, **fields):
    return dict(command_id=uuid4(), session=uuid4(), run_id=uuid4(), seq=0,
                expires=2000000000, action=action, **fields)


@pytest.mark.parametrize("action", sorted(DEMO_COMMANDS))
def test_serial_only_demo_action(action):
    assert SerialEnvelope(**packet(action)).action == action
    with pytest.raises(ValueError):
        Envelope(**packet(action))


@pytest.mark.parametrize("action", ["DEMO EXIT P1", "DEMO RESET ALL", "DEMO ENTRY EXTRA"])
def test_reject_invalid_demo_grammar(action):
    with pytest.raises(ValueError):
        SerialEnvelope(**packet(action))


def test_demo_rejects_parameters():
    with pytest.raises(ValueError):
        SerialEnvelope(**packet("DEMO P2 ON", slot="P2"))
