"""Typed data models shared across the toolkit."""

from __future__ import annotations

import enum
from dataclasses import asdict, dataclass, field
from typing import Any


class Provenance(enum.StrEnum):
    """Where a value came from. Every reported value carries one of these."""

    MEASURED_SDB = "measured:sdb"  # obtained from the TV via SDB, this run
    MEASURED_TIZEN_API = "measured:tizen-api"  # companion app, official Web API
    MEASURED_REST = "measured:tv-rest"  # TV device-info REST endpoint (:8001)
    MEASURED_HOST = "measured:host"  # measured on the computer running qn85ctl (latency, stopwatch)
    MANUAL = "manual"  # typed in by the user (e.g. read from Device Care)
    RECORDED = "recorded"  # previously recorded value, not re-confirmed this run
    INFERRED = "inferred"  # derived by reasoning, not by measurement
    UNAVAILABLE = "unavailable"  # cannot be obtained with current access


class ProbeStatus(enum.StrEnum):
    SUPPORTED = "SUPPORTED"
    UNSUPPORTED = "UNSUPPORTED"
    EMPTY_RESULT = "EMPTY_RESULT"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    TIMEOUT = "TIMEOUT"
    UNKNOWN = "UNKNOWN"


class AccessLevel(enum.IntEnum):
    RETAIL_SDB = 1
    TIZEN_WEB_API = 2
    ROOT = 3


@dataclass(slots=True)
class CommandResult:
    args: list[str]
    returncode: int | None
    stdout: str
    stderr: str
    duration_ms: float
    timed_out: bool = False
    server_restarted: bool = False

    @property
    def empty(self) -> bool:
        return not self.stdout.strip()

    @property
    def ok(self) -> bool:
        """Exit code 0 AND some output. Empty output is never treated as success."""
        return self.returncode == 0 and not self.timed_out and not self.empty


@dataclass(slots=True)
class AttachedDevice:
    serial: str
    state: str
    name: str

    @property
    def host(self) -> str | None:
        return self.serial.rsplit(":", 1)[0] if ":" in self.serial else None

    @property
    def port(self) -> int | None:
        if ":" not in self.serial:
            return None
        try:
            return int(self.serial.rsplit(":", 1)[1])
        except ValueError:
            return None


@dataclass(slots=True)
class Value:
    """A reported value with its provenance and an optional note."""

    value: Any
    provenance: Provenance
    note: str = ""
    unit: str = ""

    def to_dict(self) -> dict:
        return {"value": self.value, "provenance": str(self.provenance), "note": self.note, "unit": self.unit}


@dataclass(slots=True)
class UserApp:
    """An entry of `vd_applist` (user-facing applications)."""

    app_id: str  # Samsung store id, e.g. 3201505002589
    tizen_id: str  # Tizen application id, e.g. BEd6UQZYva.mggtizen
    package_id: str
    title: str
    run_title: str
    version: str
    installed_path: str
    install_date: str
    size_bytes: int | None
    use_count: int | None
    is_hidden: bool
    is_removable: bool
    is_multitasking: bool
    is_network: bool
    is_need_update: bool
    is_updated: bool
    featured: str
    raw: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(slots=True)
class PackageEntry:
    """An entry of `applist` (all application/service entries, NOT processes)."""

    name: str
    app_id: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(slots=True)
class ProbeResult:
    key: str
    description: str
    status: ProbeStatus
    returncode: int | None
    stdout_excerpt: str
    stderr_excerpt: str
    duration_ms: float
    cached: bool = False

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = str(self.status)
        return d
