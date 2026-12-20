"""TLS-only broker profiles for the Python endpoints."""
import ipaddress
import os
import re
import ssl
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class CloudBroker:
    host: str
    port: int
    user: str
    password: str = field(repr=False)
    ca: Path
    device: str

    @classmethod
    def from_env(cls):
        def required(key):
            value = os.getenv("PARKING_CLOUD_" + key)
            if not value:
                raise ValueError("Missing PARKING_CLOUD_" + key)
            return value

        host = required("HOST")
        labels = host.split(".")
        if ((len(labels) < 2 and host != "localhost") or len(host) > 253 or
                not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", s) for s in labels)):
            raise ValueError("Expected deployment DNS hostname for TLS/SNI")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError("Expected deployment DNS hostname for TLS/SNI")
        device = required("DEVICE")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", device):
            raise ValueError("Invalid PARKING_CLOUD_DEVICE")
        ca = Path(required("CA"))
        if not ca.is_file():
            raise ValueError("Missing deployment CA file")
        port = int(os.getenv("PARKING_CLOUD_PORT", "8883"))
        if not 1 <= port <= 65535:
            raise ValueError("Invalid TLS port")
        return cls(host, port, required("USER"), required("PASSWORD"), ca, device)

    def configure(self, client):
        context = ssl.create_default_context(cafile=str(self.ca))
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        client.tls_set_context(context)
        client.username_pw_set(self.user, self.password)


def cloud_mode():
    return mqtt_profile() == "cloud"


def mqtt_profile():
    profile = os.getenv("PARKING_MQTT_PROFILE", "local")
    if profile not in ("local", "cloud", "public-test"):
        raise ValueError("PARKING_MQTT_PROFILE must be local, cloud, or public-test")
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
