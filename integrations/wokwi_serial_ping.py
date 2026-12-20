"""Verify RFC2217 PING/PONG against the running Wokwi firmware."""
from __future__ import annotations

import argparse
import json
import sys
import time
from uuid import UUID, uuid4

DEVICE_ID = "ESP32-WOKWI-01"
MAX_FRAME_BYTES = 64 * 1024


def read_frame(port, deadline, buffer):
    while time.monotonic() < deadline:
        newline = buffer.find(b"\n")
        if newline >= 0:
            line = bytes(buffer[:newline]).rstrip(b"\r")
            del buffer[:newline + 1]
            if len(line) > MAX_FRAME_BYTES:
                raise ValueError("Received an oversized JSONL frame")
            if not line:
                continue
            frame = json.loads(line.decode("utf-8"))
            if not isinstance(frame, dict):
                raise ValueError("Expected a JSON object from the Wokwi serial device")
            return frame

        chunk = port.read(4096)
        if chunk:
            buffer.extend(chunk)
            if len(buffer) > MAX_FRAME_BYTES:
                raise ValueError("Received an unterminated JSONL frame exceeding the size limit")
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="rfc2217://127.0.0.1:4000")
    parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args()
    try:
        import serial
    except ImportError:
        print("FAIL: pyserial is missing; install firmware/wokwi_serial/requirements.txt", file=sys.stderr)
        return 2
    try:
        port = serial.serial_for_url(args.url, baudrate=115200, timeout=0.2)
    except (OSError, serial.SerialException) as exc:
        print(f"FAIL: cannot connect to {args.url}: {exc}", file=sys.stderr)
        return 2

    try:
        deadline = time.monotonic() + args.timeout
        buffer = bytearray()
        ping_id = str(uuid4())
        host_time = time.time()
        request = {
            "message_type": "ping",
            "version": 1,
            "device_id": DEVICE_ID,
            "ping_id": ping_id,
            "timestamp": host_time,
            "host_time_unix": host_time,
            "host_monotonic": time.monotonic(),
            "payload": {},
        }
        port.write((json.dumps(request, separators=(",", ":")) + "\n").encode("utf-8"))
        port.flush()
        pong_deadline = min(deadline, time.monotonic() + 5)
        while time.monotonic() < pong_deadline:
            frame = read_frame(port, pong_deadline, buffer)
            if frame is None:
                break
            if frame.get("message_type") != "pong" or frame.get("ping_id") != ping_id:
                continue
            if (frame.get("device_id") != DEVICE_ID or
                    frame.get("version") != 1 or
                    type(frame.get("seq")) is not int or frame["seq"] < 0):
                raise ValueError("Unexpected PONG identity, protocol version, or sequence")
            UUID(frame["boot_id"])
            print(f"PASS: real RFC2217 PING/PONG from {DEVICE_ID}; "
                  f"boot_id={frame['boot_id']} seq={frame['seq']}")
            return 0
        print("FAIL: Wokwi firmware did not return the matching PONG", file=sys.stderr)
        return 1
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError, serial.SerialException) as exc:
        print(f"FAIL: invalid Wokwi serial exchange: {exc}", file=sys.stderr)
        return 1
    finally:
        port.close()


if __name__ == "__main__":
    raise SystemExit(main())
