"""MQTT V2 device transport for the public-test demo broker."""
import json
import os
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .public_test_mqtt import PublicTestBroker, mqtt_profile
from .domain import ACTIONS, SENSORS, SLOTS

DEVICE = "ESP32-SIM-01"
_DEFAULT_NAMESPACE = "smartparking/public-test/spiot3d-7e39c1/v2"
NAMESPACE = os.getenv("PARKING_MQTT_NAMESPACE", _DEFAULT_NAMESPACE)
if NAMESPACE != _DEFAULT_NAMESPACE:
    raise ValueError("PARKING_MQTT_NAMESPACE does not match selected profile")
BASE = NAMESPACE + "/" + DEVICE
COMMAND, ACK, REPORT, BEAT, STATUS = [BASE+"/"+s for s in
                                      ("command", "ack", "telemetry", "heartbeat", "status")]


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command_id: UUID
    session: UUID
    run_id: UUID
    seq: int = Field(ge=0, strict=True)
    expires: float = Field(allow_inf_nan=False)
    action: str
    slot: str | None = None
    sensor: str | None = None

    @model_validator(mode="after")
    def validate_action(self):
        if self.action not in ACTIONS or self.action in ("network_off", "network_on"):
            raise ValueError("Unsupported device action")
        if self.action in ("park", "leave"):
            if self.slot not in SLOTS:
                raise ValueError("Invalid slot")
        elif self.slot is not None:
            raise ValueError("Unexpected slot")
        if self.action in ("sensor_restore", "sensor_fault"):
            if self.sensor not in SENSORS:
                raise ValueError("Invalid sensor")
        elif self.sensor is not None:
            raise ValueError("Unexpected sensor")
        return self


def client(name):
    import paho.mqtt.client as mqtt
    mqtt_profile()
    if os.getenv("MQTT_USER") or os.getenv("MQTT_PASSWORD"):
        raise ValueError("public-test profile must not use MQTT credentials")
    client_id = f"spiot3d-7e39c1-{name}-{uuid4().hex[:8]}"
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, clean_session=True)
    PublicTestBroker().configure(c)
    c.reconnect_delay_set(1, 4)
    return c


def start(c):
    config = PublicTestBroker()
    c.connect_async(config.host, config.port, keepalive=8)
    c.loop_start()


def send(c, topic, obj, retain=False):
    return c.publish(topic, json.dumps(obj, ensure_ascii=False), qos=1, retain=retain)
