"""Report assembly and export (JSON / Markdown) with explicit provenance."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from qn85ctl import __version__
from qn85ctl.benchmarking.launch_timer import compare, summarize
from qn85ctl.core import config as cfgmod
from qn85ctl.core.db import Store
from qn85ctl.core.safety import redact

PROVENANCE_LEGEND = {
    "measured:sdb": "obtained from the TV over SDB in this run",
    "measured:tizen-api": "reported by the companion app via the official Tizen SystemInfo API",
    "measured:tv-rest": "reported by the TV's device-info REST endpoint (:8001)",
    "measured:host": "measured on this computer (latency, user-confirmed stopwatch)",
    "manual": "typed in by the user (e.g. read from Device Care)",
    "recorded": "previously recorded value, not re-confirmed this run",
    "inferred": "derived by reasoning (e.g. package-name classification), not measured",
    "unavailable": "cannot be obtained with current (retail) access",
}


def benchmark_comparison(store: Store, base_label: str, latest_label: str) -> dict:
    labels = store.benchmark_labels()
    if latest_label == "latest":
        latest_label = labels[-1] if labels else latest_label
    out = {"baseline": base_label, "latest": latest_label, "scenarios": {}}
    scenarios = {r["scenario"] for r in store.benchmarks(base_label)} | {r["scenario"] for r in store.benchmarks(latest_label)}
    for scn in sorted(scenarios):
        b = store.benchmarks(base_label, scn)
        lat = store.benchmarks(latest_label, scn)
        entry = {}
        for metric in ("dispatch_ms", "visual_ready_ms", "responsive_ms", "mem_avail_before", "mem_avail_after"):
            sb = summarize([r[metric] for r in b if r["ok"]])
            sl = summarize([r[metric] for r in lat if r["ok"]])
            if sb or sl:
                entry[metric] = {"baseline": sb.to_dict() if sb else None, "latest": sl.to_dict() if sl else None,
                                 "comparison": compare(sb, sl)}
        out["scenarios"][scn] = entry
    return out


def build(sections: dict) -> dict:
    return {
        "tool": f"qn85ctl {__version__}",
        "generated": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "provenance_legend": PROVENANCE_LEGEND,
        **sections,
    }


def _md_value(v) -> str:
    if isinstance(v, dict) and "provenance" in v:
        val = "—" if v["value"] is None else f"{v['value']}{(' ' + v['unit']) if v.get('unit') else ''}"
        return f"{val} `[{v['provenance']}]` {v.get('note', '')}".strip()
    return str(v)


def to_markdown(rep: dict) -> str:
    L = [f"# qn85ctl report — {rep.get('device', {}).get('model', {}).get('value', 'Samsung TV')}",
         "", f"Generated {rep['generated']} by {rep['tool']}.", "",
         "Every value is tagged with its provenance:", ""]
    L += [f"- `{k}` — {v}" for k, v in rep["provenance_legend"].items()]
    if dev := rep.get("device"):
        L += ["", "## Device", "", "| Field | Value |", "|---|---|"]
        L += [f"| {k} | {_md_value(v)} |" for k, v in dev.items()]
    if feats := rep.get("capabilities"):
        L += ["", "## SDB capabilities (interpreted)", "", "| Feature | Status | Detail |", "|---|---|---|"]
        L += [f"| {f['label']} | {f['status']} | {f['detail']} |" for f in feats]
    if probes := rep.get("probes"):
        L += ["", "## Probe results", "", "| Probe | Status | rc | Note |", "|---|---|---|---|"]
        L += [f"| {p['description']} | {p['status']} | {p['returncode']} | {(p['stderr_excerpt'] or p['stdout_excerpt'])[:60]} |" for p in probes]
    if diag := rep.get("diagnostics"):
        L += ["", "## Diagnostics", "", "| Group | Metric | Value |", "|---|---|---|"]
        L += [f"| {d['group']} | {d['metric']} | {_md_value(d)} |" for d in diag]
    if inv := rep.get("inventory"):
        L += ["", "## Inventory", "", f"User apps: {len(inv['user_apps'])}; package entries: {inv['package_entries']} "
              "(installed entries, not running processes).", "", "| App | Version | Size MiB | Uses | Removable |", "|---|---|---|---|---|"]
        L += [f"| {a['title']} | {a['version']} | {round((a['size_bytes'] or 0) / 2**20, 1)} | {a['use_count']} | {a['is_removable']} |"
              for a in inv["user_apps"]]
        if cats := inv.get("categories"):
            L += ["", "Package categories (inferred from names):", ""]
            L += [f"- {k}: {v}" for k, v in cats.items()]
    if root := rep.get("root"):
        L += ["", "## Root feasibility", "", f"**Verdict:** {root['verdict']}", "", "Blockers:", ""]
        L += [f"- {b}" for b in root["blockers"]]
        L += ["", "| Source | Date | Claim | Applies | Quality |", "|---|---|---|---|---|"]
        L += [f"| [{e['source']}]({e['url']}) | {e['date']} | {e['claim']} | {e['applies_to_this_tv']} | {e['quality']} |" for e in root["evidence"]]
        L += ["", "Policy:", ""] + [f"- {p}" for p in root["policy"]]
    if recs := rep.get("recommendations"):
        L += ["", "## Optimization recommendations (no changes made)", ""]
        for r in recs:
            L += [f"### {r['component']}", "", f"- **Action:** {r['action']}", f"- **Evidence:** {r['evidence']}",
                  f"- **Running:** {r['running']}", f"- **Storage benefit:** {r['storage_benefit']}",
                  f"- **Memory benefit:** {r['memory_benefit']}", f"- **Performance benefit:** {r['performance_benefit']}",
                  f"- **Risks:** {r['risks']}", f"- **Reversibility:** {r['reversibility']}",
                  f"- **Confidence:** {r['confidence']}", ""]
            if r["package_ids"]:
                L += ["  Packages: " + ", ".join(f"`{p}`" for p in r["package_ids"]), ""]
    if cmp_ := rep.get("comparison"):
        L += ["", f"## Benchmark comparison: {cmp_['baseline']} → {cmp_['latest']}", ""]
        for scn, metrics in cmp_["scenarios"].items():
            for m, d in metrics.items():
                c = d["comparison"]
                L.append(f"- **{scn} / {m}:** " + (f"{c['baseline_median']} → {c['latest_median']} (Δ {c['delta_ms']}, "
                                                    f"{c['delta_pct']}%, significant={c['significant']})" if c else "insufficient data"))
    if acts := rep.get("actions"):
        L += ["", "## Executed actions", "", "| Time | Operation | Target | Outcome |", "|---|---|---|---|"]
        L += [f"| {a['ts']} | {a['operation']} | {a['target']} | {a['outcome']} |" for a in acts]
    if lim := rep.get("limitations"):
        L += ["", "## Limitations", ""] + [f"- {x}" for x in lim]
    return redact("\n".join(L)) + "\n"


def write(rep: dict, fmt: str, out_dir: Path | None = None) -> Path:
    out_dir = out_dir or cfgmod.reports_dir()
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    if fmt == "json":
        p = out_dir / f"qn85ctl-report-{stamp}.json"
        p.write_text(redact(json.dumps(rep, indent=2, ensure_ascii=False, default=str)))
    else:
        p = out_dir / f"qn85ctl-report-{stamp}.md"
        p.write_text(to_markdown(rep))
    return p


LIMITATIONS = [
    "Retail SDB: no interactive shell, no root, no system logs; plain `sdb shell <cmd>` returns exit 0 with empty output.",
    "`sdb pull` is refused for every system and application path tested (/proc, /etc, /tmp, apps_rw, sdk_tools).",
    "Running processes, per-process RAM/CPU and temperature are not observable; applist lists installed entries only.",
    "Firmware version cannot be read over retail SDB; the value shown is the user-recorded one.",
    "Total/available RAM and CPU load require the optional companion app (official Tizen SystemInfo API).",
    "Launch dispatch time is the sdb command round-trip; visual readiness is a user-confirmed stopwatch (± reaction time).",
    "App stop (`0 kill`) and uninstall (`0 vd_appuninstall`) are unverified on this firmware and disabled.",
    "Package classification is inferred from package names; it is not evidence of what is running or slow.",
]
