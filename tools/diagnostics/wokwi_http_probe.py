"""Phase 1 only. Single-process loopback HTTP bridge for a Wokwi challenge."""
import asyncio
from collections import deque
from datetime import datetime, timezone
import json
import secrets
import time
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from typing import Literal

DEVICE = "ESP32-WOKWI-PROBE"
PORT = 8765


class Packet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device: Literal["ESP32-WOKWI-PROBE"]
    session: UUID
    boot: UUID
    counter: int = Field(strict=True, ge=1, le=2147483647)


class Reply(Packet):
    request_id: UUID
    answer: str = Field(pattern=r"^[0-9a-f]{32}$")


class Telemetry(Packet):
    uptime_ms: int = Field(strict=True, ge=0, le=4294967295)


def make_bridge(token, session, *, clock=time.monotonic, emit=print):
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.router.redirect_slashes = False
    expires = clock() + 600
    calls = deque()
    boot = None
    last_counter = 0
    challenge = None
    delivered = False
    matched = False
    deadline = 0

    def event(name, **details):
        emit(json.dumps({"utc": datetime.now(timezone.utc).isoformat(),
                         "device": DEVICE, "session": str(session), "boot": str(boot),
                         "event": name, **details}))

    @app.post("/device/{operation}")
    async def receive(operation: str, request: Request):
        nonlocal boot, last_counter, challenge, delivered, matched, deadline
        if operation not in {"ready", "heartbeat", "poll", "result", "telemetry"}:
            raise HTTPException(404)
        now = clock()
        while calls and calls[0] <= now - 10:
            calls.popleft()
        if len(calls) >= 40:
            raise HTTPException(429)
        calls.append(now)
        auth = request.headers.get("authorization", "").encode()
        if now >= expires or not secrets.compare_digest(auth, ("Bearer " + token).encode()):
            raise HTTPException(401)
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            raise HTTPException(415)
        data = bytearray()
        try:
            async with asyncio.timeout(5):
                async for chunk in request.stream():
                    if len(data) + len(chunk) > 1024:
                        raise HTTPException(413)
                    data.extend(chunk)
        except TimeoutError:
            raise HTTPException(408)
        schema = {"result": Reply, "telemetry": Telemetry}.get(operation, Packet)
        try:
            msg = schema.model_validate_json(bytes(data))
        except ValidationError:
            raise HTTPException(422, "Invalid device packet")
        # No await inside this transition. Run one worker per short-lived session.
        now = clock()
        if now >= expires:
            raise HTTPException(401)
        if msg.session != session or (boot is not None and msg.boot != boot):
            raise HTTPException(409, "Session or boot mismatch")
        if msg.counter <= last_counter:
            raise HTTPException(409, "Old counter")
        if operation == "ready":
            if boot is None:
                boot = msg.boot
                challenge = {"request_id": str(uuid4()), "nonce": secrets.token_hex(16)}
                deadline = now + 90
                event("READY", request_id=challenge["request_id"])
        elif boot is None:
            raise HTTPException(409, "READY required")
        if operation == "result":
            if (not delivered or matched or now >= deadline
                    or str(msg.request_id) != challenge["request_id"]
                    or msg.answer != challenge["nonce"]):
                raise HTTPException(409, "Unmatched challenge")
            matched = True
            event("REPLY_MATCHED", request_id=str(msg.request_id))
        if operation == "telemetry":
            event("PROBE_TELEMETRY", uptime_ms=msg.uptime_ms)
        last_counter = msg.counter
        if operation == "poll" and not matched and now < deadline:
            delivered = True
            event("POLL", request_id=challenge["request_id"])
            return challenge
        return {"ok": True}

    return app


if __name__ == "__main__":
    import getpass
    import uvicorn
    # User provisions a random session secret locally, never a project credential.
    token = getpass.getpass("Paste a fresh random demo token (32+ ASCII chars, hidden): ")
    if len(token) < 32 or not token.isascii() or not token.isalnum():
        raise SystemExit("Use 32+ random ASCII letters/digits.")
    session = uuid4()
    print("SESSION", session, "TTL=600s BRIDGE=127.0.0.1:8765", flush=True)
    uvicorn.run(make_bridge(token, session), host="127.0.0.1", port=PORT,
                proxy_headers=False, access_log=False, limit_concurrency=16,
                timeout_keep_alive=3)
