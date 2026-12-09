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

import http.client
import ipaddress
import json
import re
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
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError):
        return None
    return RestInfo(host, fields, version)


# --------------------------------------------------------------------------- per-app status
@dataclass(slots=True)
class AppStatus:
    """GET :8001/api/v2/applications/<id> — `visible` means the app owns the screen right now."""

    app_id: str
    running: bool
    visible: bool
    latency_ms: float


_APP_ID_OK = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def fetch_app_status(host: str, app_id: str, *, timeout: float = 1.5, opener=urllib.request.urlopen,
                     clock=None) -> AppStatus | None:
    """Read-only. Returns None when the TV doesn't know the id, times out, is unreachable, or answers with
    a malformed response (seen in practice: "HTTP/1.1 65535" while an app is switching)."""
    import time

    ipaddress.ip_address(host)
    if not _APP_ID_OK.match(app_id):
        raise ValueError(f"malformed app id: {app_id!r}")
    clock = clock or time.perf_counter
    url = f"http://{host}:{TV_REST_PORT}/api/v2/applications/{app_id}"
    t0 = clock()
    try:
        with opener(url, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read(64 * 1024))
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError):
        return None
    if not isinstance(data, dict) or "running" not in data:
        return None
    return AppStatus(app_id, bool(data.get("running")), bool(data.get("visible")), (clock() - t0) * 1000)


# Verified on QE55QN85BAUXUA (Tizen 6.5, T-PTMDEUC-1722.1) on 2026-12-09: DELETE returned 200 "true" and the
# app reported running=false within 1 s. Same effect as closing it from Recent apps; it can be reopened normally.
CLOSE_APP_VERIFIED_ON = "QE55QN85BAUXUA, Tizen 6.5, firmware T-PTMDEUC-1722.1 (2026-12-09)"


def close_app(host: str, app_id: str, *, timeout: float = 5.0, opener=urllib.request.urlopen) -> bool:
    """DELETE :8001/api/v2/applications/<id> — closes a running app. Mutating: called once, never retried.

    Only the e2e teardown uses it, and only for apps the test itself started.
    """
    ipaddress.ip_address(host)
    if not _APP_ID_OK.match(app_id):
        raise ValueError(f"malformed app id: {app_id!r}")
    req = urllib.request.Request(f"http://{host}:{TV_REST_PORT}/api/v2/applications/{app_id}", method="DELETE")
    try:
        with opener(req, timeout=timeout) as resp:
            return resp.status == 200 and resp.read(64).strip().lower() == b"true"
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError):
        return False
