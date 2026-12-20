"""TLS-only public MQTT broker used by the Smart Parking demo."""
import os
import ssl
from dataclasses import dataclass
from pathlib import Path


def mqtt_profile():
    profile = os.getenv("PARKING_MQTT_PROFILE", "public-test")
    if profile != "public-test":
        raise ValueError("Only the public-test MQTT profile is supported")
    return profile


@dataclass(frozen=True)
class PublicTestBroker:
    host: str = "test.mosquitto.org"
    port: int = 8883
    ca: Path = Path(__file__).resolve().parents[1] / "integrations" / "mosquitto.org.crt"

    def configure(self, client):
        if not self.ca.is_file():
            raise ValueError("Missing test.mosquitto.org CA file")
        # The broker's published self-signed CA predates X.509 keyUsage rules.
        # Keep chain and hostname verification enabled while avoiding OpenSSL's
        # optional strict-profile rejection of that legacy trust anchor.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cafile=str(self.ca))
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
        context.verify_flags = 0
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        client.tls_set_context(context)
