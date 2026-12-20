"""Record MQTT frames received by the backend, WebSocket state and SQLite evidence."""

import argparse
import asyncio
import json
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
from urllib.request import urlopen

from websockets.asyncio.client import connect


def snapshot_key(snapshot):
    if snapshot:
        return snapshot["run_id"], snapshot["seq"], snapshot["slots"]


async def observe(output, duration):
    db_path = (ROOT / "data" / "public-test" / "server.sqlite3").resolve().as_uri()
    deadline = time.monotonic() + duration
    last_state = None
    seen = set()

    def record(source, data):
        print(json.dumps({"at": time.time(), "source": source, "data": data}),
              file=output, flush=True)

    def compare_http_and_sqlite(database):
        with urlopen("http://127.0.0.1:8000/api/state", timeout=3) as response:
            record("api", json.load(response))
        row = database.execute("SELECT document FROM device_state WHERE id=1").fetchone()
        if row:
            record("sqlite", json.loads(row[0]))

    with sqlite3.connect(f"{db_path}?mode=ro", uri=True) as db:
        async with connect("ws://127.0.0.1:8000/ws", open_timeout=5) as ws:
            while (remaining := deadline - time.monotonic()) > 0:
                try:
                    frame = json.loads(await asyncio.wait_for(ws.recv(), min(remaining, 5)))
                except TimeoutError:
                    continue
                if frame.get("type") != "state":
                    continue
                state = frame["data"]
                transport = state["transport"]
                for msg in reversed(state["topic_messages"]):
                    payload = msg["payload"]
                    snap = payload.get("snapshot", {})
                    result = payload.get("result", {})
                    identity = (msg["topic"], payload.get("session"),
                                snap.get("run_id"), snap.get("seq"),
                                payload.get("command_id", result.get("command_id")),
                                payload.get("status"), payload.get("online"))
                    if identity not in seen:
                        seen.add(identity)
                        record("mqtt_backend", msg)
                current = (snapshot_key(state["physical"]), transport["stale"],
                           transport["device_online"], transport["external_mqtt_connected"])
                if current != last_state:
                    record("ws", {"physical": state["physical"], "transport": transport})
                    compare_http_and_sqlite(db)
                    print(json.dumps(current), flush=True)
                    last_state = current


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seconds", type=int, default=300)
    args = parser.parse_args()
    with args.output.open("x", encoding="utf-8") as evidence:
        asyncio.run(observe(evidence, args.seconds))
