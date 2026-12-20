import json
import sys
import time
from types import SimpleNamespace
from uuid import uuid4

from integrations import wokwi_serial_ping


class SerialException(Exception):
    pass


def test_read_frame_consumes_already_buffered_jsonl_line():
    class NoReadPort:
        def read(self, _size):
            raise AssertionError("buffered frame should be parsed before another read")

    buffer = bytearray(b'{"message_type":"hello"}\n')
    assert wokwi_serial_ping.read_frame(
        NoReadPort(), time.monotonic() + 1, buffer
    ) == {"message_type": "hello"}
    assert not buffer


def test_ping_preflight_recovers_active_session_without_waiting_for_hello(monkeypatch, capsys):
    boot_id = str(uuid4())

    class PONGOnlyPort:
        def __init__(self):
            self.response = b""
            self.request = None
            self.closed = False

        def write(self, data):
            self.request = json.loads(data)
            self.response = (
                json.dumps({
                    "message_type": "pong",
                    "version": 1,
                    "device_id": wokwi_serial_ping.DEVICE_ID,
                    "ping_id": self.request["ping_id"],
                    "boot_id": boot_id,
                    "seq": 7,
                }) + "\n"
            ).encode()

        def flush(self):
            pass

        def read(self, _size):
            response, self.response = self.response, b""
            return response

        def close(self):
            self.closed = True

    port = PONGOnlyPort()
    fake_serial = SimpleNamespace(
        SerialException=SerialException,
        serial_for_url=lambda *_args, **_kwargs: port,
    )
    monkeypatch.setitem(sys.modules, "serial", fake_serial)
    monkeypatch.setattr(sys, "argv", ["wokwi_serial_ping.py", "--timeout", "1"])

    assert wokwi_serial_ping.main() == 0
    assert "PASS: real RFC2217 PING/PONG" in capsys.readouterr().out
    assert port.request["host_time_unix"] > 0
    assert port.request["host_monotonic"] > 0
    assert port.closed
