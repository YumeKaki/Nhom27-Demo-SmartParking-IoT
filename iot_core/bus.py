"""Local broker abstraction with MQTT-like topic routing and retained messages.

This class is NOT an MQTT server and does not implement the MQTT wire protocol.
The optional integration bridge forwards these exact topics to a real broker.
"""
from collections import deque
import logging
from copy import deepcopy
from .domain import now

BASE = "smartparking/v1"


class LocalTopicBus:
    def __init__(self):
        self.retained = {}
        self.messages = deque(maxlen=120)
        self.listeners = []

    def publish(self, topic: str, payload: dict, retain: bool = False):
        packet = {"topic": topic, "payload": deepcopy(payload), "at": now(), "retain": retain}
        if retain:
            self.retained[topic] = packet
        self.messages.appendleft(packet)
        for fn in list(self.listeners):
            try:
                fn(packet)
            except Exception:
                logging.getLogger(__name__).exception("Subscriber delivery failed: %s", topic)
        return packet

    def subscribe(self, listener):
        self.listeners.append(listener)
