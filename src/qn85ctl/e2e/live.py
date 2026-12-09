"""Live Driver: connects the e2e engine to a real TV.

Uses only allowlisted SDB operations (`get_state`, `vd_applist`, `was_execute`),
read-only REST GETs on :8001, and — if paired — the remote-control channel with
its navigation-key allowlist.
"""

from __future__ import annotations

import time

from qn85ctl.core.sdb_client import SdbClient
from qn85ctl.discovery.rest import AppStatus, close_app, fetch_app_status, fetch_device_info
from qn85ctl.management.app_launcher import launch
from qn85ctl.remote.control import RemoteControl


class LiveDriver:
    def __init__(self, client: SdbClient, host: str, remote: RemoteControl | None = None):
        self.client, self.host, self.remote = client, host, remote

    @property
    def has_remote(self) -> bool:
        return self.remote is not None

    def launch(self, tizen_id: str) -> tuple[bool, float]:
        out = launch(self.client, tizen_id)
        return out.accepted, out.dispatch_ms

    def status(self, status_id: str) -> AppStatus | None:
        return fetch_app_status(self.host, status_id, timeout=1.5)

    def close(self, status_id: str) -> bool:
        return close_app(self.host, status_id)

    def press(self, key: str) -> None:
        if self.remote is None:
            raise RuntimeError("remote control not paired")
        self.remote.press(key)

    def sdb_rtt(self) -> float | None:
        r = self.client.run("get_state")
        return r.duration_ms if r.returncode == 0 and r.stdout.strip() else None

    def rest_rtt(self) -> float | None:
        t0 = time.perf_counter()
        info = fetch_device_info(self.host, timeout=2.0)
        return (time.perf_counter() - t0) * 1000 if info else None

    def inventory_read(self) -> float | None:
        r = self.client.run("vd_applist")
        return r.duration_ms if r.returncode == 0 and r.stdout.strip() else None
