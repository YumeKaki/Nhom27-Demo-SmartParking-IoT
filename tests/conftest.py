"""Historical HTTP/bus regression explicitly opts into legacy mode.
Real MQTT/browser/BAT acceptance runs in separate processes with mqtt_device.
"""
import os
os.environ.setdefault('PARKING_MODE','legacy_bus')
