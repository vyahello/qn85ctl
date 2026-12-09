"""Experimental command probing: run harmless, read-only operations one at a time.

Results are cached in SQLite. Probes previously found silent, unsupported or
denied are NOT re-run unless the user passes --recheck, so known-dead commands
are never hammered.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from qn85ctl.core.db import Store
from qn85ctl.core.models import ProbeResult, ProbeStatus
from qn85ctl.core.sdb_client import OPERATIONS, SdbClient, Verification, classify

STICKY = {ProbeStatus.EMPTY_RESULT, ProbeStatus.UNSUPPORTED, ProbeStatus.PERMISSION_DENIED}
PROBE_APP = "BEd6UQZYva.mggtizen"  # appid2pid probe target; read-only query

PROBE_KEYS = [
    "get_state", "get_serialno", "capability",
    "probe_shell_uptime", "probe_shell_meminfo", "probe_shell_id", "probe_shell_df",
    "probe_app_launcher_s", "probe_appid2pid", "probe_vd_appinfo", "probe_pull_meminfo",
]


def run_probes(client: SdbClient, store: Store, serial: str, *, recheck: bool = False) -> list[ProbeResult]:
    results: list[ProbeResult] = []
    with tempfile.TemporaryDirectory(prefix="qn85probe-") as tmp:
        for key in PROBE_KEYS:
            op = OPERATIONS[key]
            assert op.verification in (Verification.VERIFIED, Verification.PROBE_ONLY) and not op.mutating
            prev = store.latest_probe(key)
            if prev and not recheck and ProbeStatus(prev["status"]) in STICKY:
                results.append(ProbeResult(key, op.description, ProbeStatus(prev["status"]), prev["returncode"],
                                           prev["stdout_excerpt"] or "", prev["stderr_excerpt"] or "",
                                           prev["duration_ms"] or 0.0, cached=True))
                continue
            arg = None
            if key == "probe_appid2pid":
                arg = PROBE_APP
            elif key == "probe_pull_meminfo":
                arg = str(Path(tmp) / "meminfo.txt")
            r = client.run(key, arg)
            pr = ProbeResult(key, op.description, classify(r), r.returncode,
                             r.stdout.strip()[:300], r.stderr.strip()[:300], r.duration_ms)
            store.add_probe(serial, pr)
            results.append(pr)
    return results
