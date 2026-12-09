"""SQLite persistence for snapshots, measurements, benchmarks, probes and actions.

The raw DUID is never stored.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path
from typing import Any

from qn85ctl.core import config as cfgmod
from qn85ctl.core.safety import redact

SCHEMA = """
CREATE TABLE IF NOT EXISTS capability_snapshots (
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, serial TEXT, model TEXT,
  tizen TEXT, firmware TEXT, firmware_provenance TEXT, caps_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS inventory_snapshots (
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, serial TEXT, kind TEXT NOT NULL,
  item_count INTEGER NOT NULL, data_json TEXT NOT NULL, reason TEXT);
CREATE TABLE IF NOT EXISTS measurements (
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, serial TEXT, metric TEXT NOT NULL,
  value REAL, unit TEXT, provenance TEXT NOT NULL, source TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS benchmarks (
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, serial TEXT, scenario TEXT NOT NULL,
  app_id TEXT, label TEXT, run_index INTEGER, dispatch_ms REAL, wascmd_ms REAL,
  visual_ready_ms REAL, responsive_ms REAL, mem_avail_before REAL, mem_avail_after REAL,
  cpu_before REAL, cpu_after REAL, ok INTEGER, notes TEXT);
CREATE TABLE IF NOT EXISTS probes (
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, serial TEXT, probe_key TEXT NOT NULL,
  status TEXT NOT NULL, returncode INTEGER, stdout_excerpt TEXT, stderr_excerpt TEXT, duration_ms REAL);
CREATE TABLE IF NOT EXISTS recommendations (
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, serial TEXT, data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS actions (
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, serial TEXT, operation TEXT NOT NULL,
  target TEXT, command TEXT, outcome TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS idx_meas_metric_ts ON measurements(metric, ts);
CREATE INDEX IF NOT EXISTS idx_bench_label ON benchmarks(label, scenario);
"""


def now_iso() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds")


SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS e2e_runs (
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, serial TEXT, label TEXT NOT NULL, suite TEXT NOT NULL,
  grade TEXT NOT NULL, result_json TEXT NOT NULL, verdict_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_e2e_label ON e2e_runs(label);
"""

SCHEMA_VERSION = 2

# Ordered migrations: index i upgrades a database from user_version i to i+1.
# Never edit a shipped migration; append a new one and bump SCHEMA_VERSION.
MIGRATIONS: list[str] = [SCHEMA, SCHEMA_V2]


class Store:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else cfgmod.db_path()
        self.conn = sqlite3.connect(self.path, timeout=10)
        self.conn.row_factory = sqlite3.Row
        if str(self.path) != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")  # CLI and monitor receiver write concurrently
        self.conn.execute("PRAGMA busy_timeout=10000")
        self._migrate()

    def _migrate(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"{self.path} has schema v{version}, newer than this qn85ctl (v{SCHEMA_VERSION}). Upgrade qn85ctl."
            )
        for i in range(version, SCHEMA_VERSION):
            self.conn.executescript(MIGRATIONS[i])
            self.conn.execute(f"PRAGMA user_version={i + 1}")
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _insert(self, table: str, row: dict[str, Any]) -> int:
        cols = ", ".join(row)
        qs = ", ".join("?" for _ in row)
        # table/column names come from internal callers only; values are bound parameters
        cur = self.conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({qs})", tuple(row.values()))  # noqa: S608
        self.conn.commit()
        return cur.lastrowid

    # snapshots ---------------------------------------------------------
    def add_capability_snapshot(self, serial, model, tizen, firmware, firmware_prov, caps: dict) -> int:
        return self._insert("capability_snapshots", dict(
            ts=now_iso(), serial=serial, model=model, tizen=tizen, firmware=firmware,
            firmware_provenance=firmware_prov, caps_json=json.dumps(caps, sort_keys=True)))

    def add_inventory_snapshot(self, serial, kind: str, items: list[dict], reason: str = "") -> int:
        return self._insert("inventory_snapshots", dict(
            ts=now_iso(), serial=serial, kind=kind, item_count=len(items),
            data_json=redact(json.dumps(items, ensure_ascii=False)), reason=reason))

    def inventory_snapshots(self, kind: str, limit: int = 2) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM inventory_snapshots WHERE kind=? ORDER BY id DESC LIMIT ?", (kind, limit)).fetchall()

    def latest_capability(self) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM capability_snapshots ORDER BY id DESC LIMIT 1").fetchone()

    # measurements -------------------------------------------------------
    def add_measurement(self, metric, value, unit, provenance, source="", note="", serial=None, ts=None) -> int:
        return self._insert("measurements", dict(
            ts=ts or now_iso(), serial=serial, metric=metric, value=value, unit=unit,
            provenance=str(provenance), source=source, note=note))

    def latest_measurement(self, metric: str, max_age_s: float | None = None, before: str | None = None):
        q = "SELECT * FROM measurements WHERE metric=?"
        params: list[Any] = [metric]
        if before:
            q += " AND ts<=?"
            params.append(before)
        q += " ORDER BY ts DESC LIMIT 1"
        row = self.conn.execute(q, params).fetchone()
        if row and max_age_s is not None:
            ref = dt.datetime.fromisoformat(before) if before else dt.datetime.now(dt.UTC)
            if (ref - dt.datetime.fromisoformat(row["ts"])).total_seconds() > max_age_s:
                return None
        return row

    def first_measurement_after(self, metric: str, after: str):
        return self.conn.execute(
            "SELECT * FROM measurements WHERE metric=? AND ts>=? ORDER BY ts ASC LIMIT 1", (metric, after)).fetchone()

    def measurements(self, metric: str | None = None, limit: int = 1000) -> list[sqlite3.Row]:
        if metric:
            return self.conn.execute(
                "SELECT * FROM measurements WHERE metric=? ORDER BY ts DESC LIMIT ?", (metric, limit)).fetchall()
        return self.conn.execute("SELECT * FROM measurements ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()

    # benchmarks ---------------------------------------------------------
    def add_benchmark(self, **row) -> int:
        row.setdefault("ts", now_iso())
        return self._insert("benchmarks", row)

    def benchmarks(self, label: str | None = None, scenario: str | None = None) -> list[sqlite3.Row]:
        q, params = "SELECT * FROM benchmarks WHERE 1=1", []
        if label:
            q += " AND label=?"
            params.append(label)
        if scenario:
            q += " AND scenario=?"
            params.append(scenario)
        return self.conn.execute(q + " ORDER BY id", params).fetchall()

    def benchmark_labels(self) -> list[str]:
        rows = self.conn.execute("SELECT label, MAX(id) m FROM benchmarks GROUP BY label ORDER BY m").fetchall()
        return [r["label"] for r in rows if r["label"]]

    # probes / actions / recommendations ---------------------------------
    def add_probe(self, serial, probe) -> int:
        return self._insert("probes", dict(
            ts=now_iso(), serial=serial, probe_key=probe.key, status=str(probe.status),
            returncode=probe.returncode, stdout_excerpt=redact(probe.stdout_excerpt),
            stderr_excerpt=redact(probe.stderr_excerpt), duration_ms=probe.duration_ms))

    def latest_probe(self, key: str):
        return self.conn.execute(
            "SELECT * FROM probes WHERE probe_key=? ORDER BY id DESC LIMIT 1", (key,)).fetchone()

    def add_action(self, serial, operation, target, command, outcome, detail="") -> int:
        return self._insert("actions", dict(
            ts=now_iso(), serial=serial, operation=operation, target=target,
            command=redact(command), outcome=outcome, detail=redact(detail)))

    def actions(self, limit: int = 50) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM actions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def add_recommendations(self, serial, data: list[dict]) -> int:
        return self._insert("recommendations", dict(ts=now_iso(), serial=serial, data_json=json.dumps(data)))

    # e2e runs -----------------------------------------------------------
    def add_e2e_run(self, serial, label: str, suite: str, grade: str, result: dict, verdict: dict) -> int:
        return self._insert("e2e_runs", dict(
            ts=now_iso(), serial=serial, label=label, suite=suite, grade=grade,
            result_json=redact(json.dumps(result, ensure_ascii=False)),
            verdict_json=redact(json.dumps(verdict, ensure_ascii=False))))

    def e2e_runs(self, label: str | None = None, limit: int = 50) -> list[sqlite3.Row]:
        if label:
            return self.conn.execute(
                "SELECT * FROM e2e_runs WHERE label=? ORDER BY id DESC LIMIT ?", (label, limit)).fetchall()
        return self.conn.execute("SELECT * FROM e2e_runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
