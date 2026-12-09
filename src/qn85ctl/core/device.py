"""DeviceContext: resolves sdb, selects the TV, and exposes the client + store."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field

from qn85ctl.core.capability import parse_capabilities
from qn85ctl.core.config import TV_SDBD_PORT, Config
from qn85ctl.core.db import Store
from qn85ctl.core.exceptions import DeviceNotFoundError
from qn85ctl.core.models import AttachedDevice, Provenance, Value
from qn85ctl.core.sdb_client import SdbClient, locate_sdb
from qn85ctl.discovery.devices import parse_devices, select_device

_GENERIC_NAMES = {"", "tizen", "unknown", "emulator"}


@dataclass
class DeviceContext:
    config: Config
    client: SdbClient
    store: Store
    device: AttachedDevice | None = None
    reconnected: bool = False
    _caps: dict[str, str] | None = field(default=None, repr=False)
    _rest: object | None = field(default=None, repr=False)
    _rest_loaded: bool = field(default=False, repr=False)

    @classmethod
    def create(cls, *, need_device: bool = True, interactive: bool | None = None) -> DeviceContext:
        cfg = Config.load()
        sdb = locate_sdb(cfg.sdb_path)
        ctx = cls(config=cfg, client=SdbClient(sdb), store=Store())
        if need_device:
            ctx.attach(interactive=sys.stdin.isatty() if interactive is None else interactive)
        return ctx

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> DeviceContext:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def list_devices(self) -> list[AttachedDevice]:
        r = self.client.run("devices")
        return parse_devices(r.stdout)

    def _try_reconnect(self) -> bool:
        """One `sdb connect` to the last known address. Connecting changes nothing on the TV."""
        host = self.config.last_known_host
        if not host:
            return False
        r = self.client.run("connect", f"{host}:{TV_SDBD_PORT}")
        out = (r.stdout + r.stderr).lower()
        return r.returncode == 0 and "connected" in out and "unable" not in out and "failed" not in out

    def attach(self, *, interactive: bool) -> AttachedDevice:
        devices = self.list_devices()
        ready = [d for d in devices if d.state == "device"]
        preferred = self.config.selected_serial
        if (not ready or (preferred and preferred not in {d.serial for d in ready})) and self._try_reconnect():
            self.reconnected = True
            devices = self.list_devices()
        dev = select_device(devices, preferred, interactive=interactive)
        self.device = dev
        self.client.serial = dev.serial
        if self.config.selected_serial != dev.serial or (dev.host and self.config.last_known_host != dev.host):
            self.config.selected_serial = dev.serial
            if dev.host:
                self.config.last_known_host = dev.host
            self.config.save()
        return dev

    @property
    def serial(self) -> str:
        if not self.device:
            raise DeviceNotFoundError("No device attached.")
        return self.device.serial

    def capabilities(self, refresh: bool = False) -> dict[str, str]:
        if self._caps is None or refresh:
            r = self.client.run_checked("capability")
            self._caps = parse_capabilities(r.stdout)
        return self._caps

    def rest_info(self):
        """Device info from the TV's :8001 REST endpoint, or None (cached per run)."""
        if not self._rest_loaded:
            from qn85ctl.discovery.rest import fetch_device_info

            host = (self.device.host if self.device else None) or self.config.last_known_host
            self._rest = fetch_device_info(host) if host else None
            self._rest_loaded = True
        return self._rest

    # Identity ----------------------------------------------------------
    def model(self) -> Value:
        if self.device and self.device.name.strip().lower() not in _GENERIC_NAMES:
            return Value(self.device.name, Provenance.MEASURED_SDB, "device name reported by `sdb devices`")
        rest = self.rest_info()
        if rest and rest.fields.get("modelName"):
            return Value(rest.fields["modelName"], Provenance.MEASURED_REST, "TV REST endpoint :8001 modelName")
        if rec := self.config.recorded.get("model"):
            return Value(rec, Provenance.RECORDED, "set with `qn85ctl config set model`")
        return Value(None, Provenance.UNAVAILABLE, "not reported; set with `qn85ctl config set model <code>`")

    def firmware(self) -> Value:
        rest = self.rest_info()
        if rest and rest.firmware:
            return Value(rest.firmware, Provenance.MEASURED_REST, "TV REST endpoint :8001 firmwareVersion")
        if rec := self.config.recorded.get("firmware"):
            return Value(rec, Provenance.RECORDED,
                         "recorded with `qn85ctl config set firmware`; retail SDB can't read it — "
                         "confirm in Settings > Support > About This TV")
        return Value(None, Provenance.UNAVAILABLE,
                     "not readable over retail SDB; record it with `qn85ctl config set firmware <version>`")

    def tizen_version(self) -> Value:
        caps = self.capabilities()
        if v := caps.get("platform_version"):
            return Value(v, Provenance.MEASURED_SDB, "capability platform_version")
        return Value(None, Provenance.UNAVAILABLE)
