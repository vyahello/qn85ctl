"""Samsung TV device-info REST endpoint: GET http://<tv>:8001/api/v2/

Read-only, unauthenticated, and available on 2016+ Samsung TVs whenever the
TV's network stack is up — including standby, where SDB may be unavailable.
It reports power state, model name/code and network type; on retail firmware
`firmwareVersion` is usually "Unknown".

The response also contains identifiers (duid, id, udn, wifiMac, ip). Only the
allowlisted fields below are kept; identifiers are registered as secrets so
they are redacted if they ever appear elsewhere.
"""

from __future__ import annotations

import ipaddress
import json
import urllib.error
import urllib.request
from dataclasses import dataclass

from qn85ctl.core.config import TV_REST_PORT
from qn85ctl.core.safety import register_secret

SAFE_DEVICE_FIELDS = (
    "modelName", "model", "OS", "PowerState", "firmwareVersion", "type", "networkType", "resolution",
    "developerMode", "TokenAuthSupport", "VoiceSupport", "GamePadSupport", "FrameTVSupport",
    "Language", "countryCode", "smartHubAgreement",
)
SECRET_DEVICE_FIELDS = ("duid", "id", "udn", "wifiMac", "ip", "developerIP", "name")


@dataclass(slots=True)
class RestInfo:
    host: str
    fields: dict[str, str]
    api_version: str | None

    @property
    def power_state(self) -> str | None:
        return self.fields.get("PowerState")

    @property
    def firmware(self) -> str | None:
        fw = self.fields.get("firmwareVersion")
        return fw if fw and fw.lower() != "unknown" else None


def parse_device_info(payload: dict) -> tuple[dict[str, str], str | None]:
    dev = payload.get("device") if isinstance(payload, dict) else None
    if not isinstance(dev, dict):
        raise ValueError("response has no 'device' object")
    for k in SECRET_DEVICE_FIELDS:
        v = dev.get(k)
        if isinstance(v, str) and len(v) >= 6 and not _is_plain_ip(v):
            register_secret(v)
    kept = {k: str(dev[k]) for k in SAFE_DEVICE_FIELDS if k in dev}
    return kept, payload.get("version")


def _is_plain_ip(v: str) -> bool:
    try:
        ipaddress.ip_address(v)
        return True
    except ValueError:
        return False


def fetch_device_info(host: str, *, timeout: float = 3.0, opener=urllib.request.urlopen) -> RestInfo | None:
    """Return device info, or None if the endpoint isn't reachable. Never raises on network errors."""
    ipaddress.ip_address(host)  # only literal IPs; no hostname lookups or redirects to elsewhere
    url = f"http://{host}:{TV_REST_PORT}/api/v2/"
    try:
        with opener(url, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            body = resp.read(256 * 1024)
        fields, version = parse_device_info(json.loads(body))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    return RestInfo(host, fields, version)
