"""Smart Parking IoT 3D demo; run with: python app.py"""
from __future__ import annotations
import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Header
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from iot_core.service import ParkingService, PersistenceError
from iot_core.domain import DomainError, ACTIONS, SENSORS
from iot_core.layout import SLOTS, metadata

ROOT = Path(__file__).resolve().parent
service: ParkingService
bridge = None
telegram = None


@asynccontextmanager
async def lifecycle(_app):
    global service, bridge, telegram
    mode = os.getenv("PARKING_MODE", "mqtt_device")
    if mode not in ("mqtt_device", "legacy_bus", "wokwi_serial"):
        raise ValueError("PARKING_MODE must be mqtt_device, wokwi_serial, or explicit legacy_bus")
    remote = mode in ("mqtt_device", "wokwi_serial")
    from iot_core.telegram_notifier import TelegramNotifier
    telegram = TelegramNotifier()
    if mode == "mqtt_device":
        from iot_core.device_adapter import DeviceAdapter
        service = DeviceAdapter(os.getenv("MQTT_HISTORY_DB", str(ROOT/"data"/"local-v3"/"server.sqlite3")))
    elif mode == "wokwi_serial":
        from iot_core.wokwi_serial_adapter import WokwiSerialAdapter
        service = WokwiSerialAdapter(
            os.getenv("WOKWI_SERIAL_DB", str(ROOT/"data"/"wokwi-serial"/"server.sqlite3")),
            os.getenv("WOKWI_SERIAL_URL", "rfc2217://127.0.0.1:4015"),
        )
    else:
        service = ParkingService(os.getenv("PARKING_DB", str(ROOT / "data" / "parking.sqlite3")))
    telegram.start(getattr(service, "snap", None))
    if hasattr(service, "on_commit"):
        service.on_commit = telegram.on_commit
    bridge = None
    async def tick():
        while True:
            await asyncio.sleep(3)
            service.heartbeat()
            telegram.observe_state(service.public_state())
    service.loop = asyncio.get_running_loop()
    task = asyncio.create_task(tick())
    if mode == "mqtt_device":
        from iot_core.device_wire import start
        start(service.client)
    elif mode == "wokwi_serial":
        service.start()
    elif os.getenv("MQTT_HOST"):
        try:
            from iot_core.mqtt_bridge import MQTTBridge
            bridge = MQTTBridge(service, asyncio.get_running_loop())
            bridge.start()
        except Exception as exc:
            print("[MQTT optional bridge disabled]", str(exc))
    try:
        yield
    finally:
        task.cancel()
        try: await task
        except asyncio.CancelledError: pass
        if bridge: bridge.stop()
        service.close()
        telegram.close()

app = FastAPI(title="Smart Parking IoT 3D", version="1.0.0", lifespan=lifecycle)


class Command(BaseModel):
    action: str = Field(min_length=1, max_length=40)
    slot: str | None = None
    sensor: str | None = None


def check_token(token):
    required = os.getenv("PARKING_DEMO_TOKEN")
    if required and token != required:
        raise HTTPException(status_code=401, detail="Invalid demo control token")


@app.get("/api/state")
def get_state():
    return service.public_state()


@app.get("/api/telegram/status")
def telegram_status():
    return telegram.status() if telegram else {"configured": False, "service_ready": False,
                                                "last_notification_result": "NOT_CONFIGURED"}


@app.post("/api/command")
def command(cmd: Command, x_demo_token: str | None = Header(default=None)):
    check_token(x_demo_token)
    try:
        return service.execute_with_state(cmd.action, slot=cmd.slot, sensor=cmd.sensor)
    except DomainError as err:
        raise HTTPException(status_code=409, detail=str(err)) from err
    except PersistenceError as err:
        raise HTTPException(status_code=503, detail=str(err)) from err
    except TimeoutError as err:
        raise HTTPException(status_code=504, detail=str(err)) from err


@app.get("/api/events")
def events(limit: int = 30):
    return service.storage.events(limit)


@app.get("/api/telemetry")
def telemetry(limit: int = 30):
    return service.storage.telemetry(limit)


@app.get("/api/schema")
def schema():
    mode = os.getenv("PARKING_MODE", "mqtt_device")
    if mode == "mqtt_device":
        from iot_core import device_wire as w
        return {"actions":[a for a in ACTIONS if not a.startswith("network_")],
                "sensors":SENSORS,"slots":SLOTS, "layout":metadata(),"topics":[w.COMMAND,w.ACK,w.REPORT,w.BEAT,w.STATUS]}
    if mode == "wokwi_serial":
        return {"actions":[a for a in ACTIONS if not a.startswith("network_")],
                "sensors":SENSORS,"slots":SLOTS,"layout":metadata(),
                "topics":["wokwi/ESP32-WOKWI-01/command","wokwi/ESP32-WOKWI-01/ack",
                          "wokwi/ESP32-WOKWI-01/telemetry"]}
    return {"actions": ACTIONS, "sensors": SENSORS, "slots": SLOTS, "layout":metadata(),
            "topics": ["smartparking/v1/esp32/telemetry", "smartparking/v1/esp32/events", "smartparking/v1/esp32/alerts", "smartparking/v1/esp32/keep_alive", "smartparking/v1/cmd/command", "smartparking/v1/cmd/ack"]}


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    queue = asyncio.Queue(maxsize=5)
    service.subscribers.add(queue)
    try:
        await websocket.send_json({"type": "state", "data": service.public_state()})
        while True:
            msg = await queue.get()
            await websocket.send_json(msg)
    except WebSocketDisconnect:
        pass
    finally:
        service.subscribers.discard(queue)


@app.get("/overview")
def overview():
    return FileResponse(ROOT / "web" / "overview.html")


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html")


app.mount("/web", StaticFiles(directory=ROOT / "web"), name="web")


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PARKING_HTTP_PORT", os.getenv("PARKING_PORT", "8000")))
    print(f"Smart Parking 3D: http://127.0.0.1:{port}")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
