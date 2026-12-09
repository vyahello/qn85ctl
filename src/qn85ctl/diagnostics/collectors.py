"""Capability-aware diagnostics.

Every item states its provenance. On retail Samsung firmware, ordinary Linux
commands return nothing, so RAM/CPU can only come from the companion Tizen app
(official SystemInfo API) or from values the user reads off Samsung Device Care.
Nothing here fabricates a number.
"""

from __future__ import annotations

import datetime as dt
import socket
import statistics
import time
from dataclasses import dataclass

from qn85ctl.core.db import Store
from qn85ctl.core.models import Provenance, Value

COMPANION_MAX_AGE_S = 15 * 60

# Metrics the user may record manually (e.g. from Settings > Device Care).
MANUAL_METRICS = {
    "devicecare_ram_used_pct": "%",
    "devicecare_storage_used_gb": "GB",
    "devicecare_storage_total_gb": "GB",
    "devicecare_storage_free_gb": "GB",
}


@dataclass(slots=True)
class Item:
    group: str
    metric: str
    value: Value

    def to_dict(self) -> dict:
        return {"group": self.group, "metric": self.metric, **self.value.to_dict()}


def _age(ts: str) -> float:
    return (dt.datetime.now(dt.UTC) - dt.datetime.fromisoformat(ts)).total_seconds()


def _companion(store: Store, metric: str, unit: str, scale: float = 1.0) -> Value:
    row = store.latest_measurement(metric)
    if row is None:
        return Value(None, Provenance.UNAVAILABLE,
                     "no companion samples — run `qn85ctl monitor start` and open the Tizen Monitor app", unit)
    age = _age(row["ts"])
    note = f"companion SystemInfo API sample from {row['ts']} ({age / 60:.0f} min ago)"
    if age > COMPANION_MAX_AGE_S:
        note += " — STALE"
    return Value(round(row["value"] * scale, 2), Provenance.MEASURED_TIZEN_API, note, unit)


def _manual(store: Store, metric: str) -> Value | None:
    row = store.latest_measurement(metric)
    if row is None:
        return None
    return Value(row["value"], Provenance.MANUAL, f"entered {row['ts']}" + (f": {row['note']}" if row["note"] else ""),
                 row["unit"] or "")


UNAVAIL_SHELL = "retail SDB: no shell (`shell cat /proc/meminfo` → exit 0, empty) and `pull /proc/*` refused"


def memory(store: Store) -> list[Item]:
    items = [
        Item("memory", "total_ram", _companion(store, "mem_total_bytes", "MiB", 1 / 2**20)),
        Item("memory", "available_ram", _companion(store, "mem_available_bytes", "MiB", 1 / 2**20)),
    ]
    tot, av = store.latest_measurement("mem_total_bytes"), store.latest_measurement("mem_available_bytes")
    if tot and av and tot["ts"] == av["ts"] and 0 < av["value"] <= tot["value"]:
        items.append(Item("memory", "used_ram", Value(round((tot["value"] - av["value"]) / 2**20, 1),
                                                      Provenance.MEASURED_TIZEN_API, "total − available, same sample", "MiB")))
    else:
        items.append(Item("memory", "used_ram", Value(None, Provenance.UNAVAILABLE, "needs a valid paired companion sample", "MiB")))
    if m := _manual(store, "devicecare_ram_used_pct"):
        items.append(Item("memory", "devicecare_ram_used", m))
    items.append(Item("memory", "per_process_memory", Value(None, Provenance.UNAVAILABLE,
                                                             "no API or SDB route exposes per-process memory on retail firmware")))
    items.append(Item("memory", "/proc/meminfo", Value(None, Provenance.UNAVAILABLE, UNAVAIL_SHELL)))
    return items


def cpu(store: Store, caps: dict[str, str]) -> list[Item]:
    items = [
        Item("cpu", "architecture", Value(f"{caps.get('cpu_arch', '?')} / {caps.get('architecture', '?')}-bit",
                                          Provenance.MEASURED_SDB, "capability cpu_arch/architecture")),
        Item("cpu", "cpu_load", _companion(store, "cpu_load_ratio", "%", 100.0)),
        Item("cpu", "per_process_cpu", Value(None, Provenance.UNAVAILABLE, "no ps/top; appid2pid returns nothing")),
        Item("cpu", "temperature", Value(None, Provenance.UNAVAILABLE, "not exposed by retail SDB or the public Web API")),
    ]
    return items


def storage(store: Store, apps: list | None) -> list[Item]:
    items: list[Item] = []
    if apps is not None:
        total = sum(a.size_bytes or 0 for a in apps)
        items.append(Item("storage", "user_apps_total_size", Value(round(total / 2**20, 1), Provenance.MEASURED_SDB,
                                                                   f"sum of vd_applist app_size over {len(apps)} apps (Samsung-reported)", "MiB")))
        for a in sorted(apps, key=lambda a: -(a.size_bytes or 0)):
            items.append(Item("storage", f"app_size:{a.title}", Value(round((a.size_bytes or 0) / 2**20, 1),
                                                                    Provenance.MEASURED_SDB, a.tizen_id, "MiB")))
    for k in ("devicecare_storage_used_gb", "devicecare_storage_free_gb", "devicecare_storage_total_gb"):
        if m := _manual(store, k):
            items.append(Item("storage", k, m))
    items.append(Item("storage", "filesystem_free_space", Value(None, Provenance.UNAVAILABLE,
                                                                "`shell df -h /opt` → exit 0, empty output; record Device Care values manually")))
    items.append(Item("storage", "app_cache_and_data", Value(None, Provenance.UNAVAILABLE,
                                                             "app data dirs cannot be read or pulled with retail SDB")))
    return items


def network(client, host: str | None, port: int | None, rest=None, samples: int = 5) -> list[Item]:
    items: list[Item] = []
    if rest is not None:
        items.append(Item("network", "tv_network_type", Value(rest.fields.get("networkType"), Provenance.MEASURED_REST,
                                                               "TV REST endpoint :8001")))
        items.append(Item("network", "tv_power_state", Value(rest.power_state, Provenance.MEASURED_REST, "TV REST endpoint :8001")))
    rtts = []
    for _ in range(samples):
        r = client.run("get_state")
        if r.returncode == 0 and "device" in r.stdout:
            rtts.append(r.duration_ms)
    if rtts:
        items.append(Item("network", "sdb_get_state_rtt_median", Value(round(statistics.median(rtts), 1), Provenance.MEASURED_HOST,
                                                                       f"{len(rtts)}/{samples} OK, min {min(rtts):.1f} max {max(rtts):.1f}; includes sdb client/server overhead", "ms")))
    else:
        items.append(Item("network", "sdb_get_state_rtt_median", Value(None, Provenance.UNAVAILABLE, "get-state failed")))
    if host and port:
        conns = []
        for _ in range(samples):
            t = time.perf_counter()
            try:
                with socket.create_connection((host, port), timeout=2):
                    conns.append((time.perf_counter() - t) * 1000)
            except OSError:
                pass
        items.append(Item("network", "tcp_connect_sdbd_median",
                          Value(round(statistics.median(conns), 2) if conns else None,
                                Provenance.MEASURED_HOST if conns else Provenance.UNAVAILABLE,
                                f"TCP connect host → {host}:{port}, {len(conns)}/{samples} OK", "ms")))
    items.append(Item("network", "tv_internet_throughput", Value(None, Provenance.UNAVAILABLE,
                                                                 "not measurable from SDB; use Settings > Network > Network Status")))
    return items


def performance(store: Store) -> list[Item]:
    rows = store.benchmarks()
    if not rows:
        return [Item("performance", "benchmarks", Value(None, Provenance.UNAVAILABLE,
                                                        "no benchmarks yet — run `qn85ctl apps benchmark --name MEGOGO`"))]
    items = []
    by_scn: dict[str, list] = {}
    for r in rows:
        by_scn.setdefault(r["scenario"], []).append(r)
    for scn, rs in by_scn.items():
        vis = [r["visual_ready_ms"] for r in rs if r["visual_ready_ms"] is not None]
        disp = [r["dispatch_ms"] for r in rs if r["dispatch_ms"] is not None]
        if disp:
            items.append(Item("performance", f"{scn}:dispatch_median", Value(round(statistics.median(disp)), Provenance.MEASURED_HOST,
                                                                             f"n={len(disp)}; command round-trip, NOT startup time", "ms")))
        if vis:
            items.append(Item("performance", f"{scn}:visual_ready_median", Value(round(statistics.median(vis)), Provenance.MEASURED_HOST,
                                                                                 f"n={len(vis)}; host stopwatch stopped by the user's Enter press (±reaction time)", "ms")))
    return items
