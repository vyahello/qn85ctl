"""Persist e2e runs and render them as Markdown."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from qn85ctl.benchmarking.launch_timer import slug
from qn85ctl.core import config as cfgmod
from qn85ctl.core.db import Store
from qn85ctl.e2e.engine import RunResult
from qn85ctl.e2e.verdict import TH, Verdict

SEV_ICON = {"ok": "✅", "info": "ℹ️", "warn": "⚠️", "critical": "❌"}


def save(store: Store, serial: str | None, label: str, res: RunResult, verdict: Verdict) -> int:
    """One e2e_runs row, plus per-sample benchmark rows so `report --compare` works on e2e labels."""
    run_id = store.add_e2e_run(serial, label, res.suite, verdict.grade, res.to_dict(), verdict.to_dict())
    for s in res.samples:
        if s.scenario not in {"launch", "return_home"}:
            continue
        kind = "" if s.scenario == "return_home" else (":warm" if s.warm else ":cold" if s.warm is False else "")
        store.add_benchmark(serial=serial, scenario=f"e2e:{s.scenario}:{slug(s.app or '')}{kind}", app_id=s.app,
                            label=label, run_index=s.round, visual_ready_ms=s.value_ms, ok=int(s.ok),
                            notes=f"automated (TV-reported visibility); run {run_id}; {s.note}".strip("; "))
    return run_id


def _fmt(st: dict | None) -> str:
    if not st:
        return "—"
    return f"{st['p50']:.0f} ms (p95 {st['p95']:.0f}, n={st['n']})"


def markdown(label: str, res: RunResult, v: Verdict, model: str | None, when: str | None = None) -> str:
    when = when or dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    m = v.metrics
    L = [f"# TV performance e2e — {label}", "",
         f"- **When:** {when}", f"- **TV:** {model or 'unknown'}", f"- **Suite:** {res.suite}",
         f"- **Remote control:** {'paired (Home key automated)' if res.has_remote else 'not paired'}", "",
         f"## Verdict: **{v.grade}**", "", v.summary, "", "## Findings", ""]
    for f in v.findings:
        L.append(f"- {SEV_ICON.get(f.severity, '')} **{f.title}** — {f.evidence}"
                 + (f"  \n  → {f.recommendation}" if f.recommendation else "")
                 + (f"  \n  _cause confidence: {f.confidence}_" if f.recommendation else ""))
    L += ["", "## How to speed it up (from this run)", ""]
    if v.playbook:
        L += [f"{i}. {step}" for i, step in enumerate(v.playbook, 1)]
        L += ["", "Change **one** thing, then re-run the same suite with a new `--label` and "
                  "`qn85ctl e2e compare <before> <after>`."]
    else:
        L.append("Nothing to change — the TV met every target in this run.")
    L += ["", "## Measurements", "", "| Metric | p50 (p95, n) |", "|---|---|",
          f"| SDB round trip | {_fmt(m.get('sdb_rtt'))} |",
          f"| TV REST round trip | {_fmt(m.get('rest_rtt'))} |",
          f"| App inventory read | {_fmt(m.get('inventory_read'))} |",
          f"| Launch → on screen, warm | {_fmt(m.get('launch_warm_all'))} |",
          f"| Launch → on screen, cold | {_fmt(m.get('launch_cold_all'))} |",
          f"| Home → app off screen | {_fmt(m.get('return_home'))} |", "",
          "| App | Warm | Cold | Failures | Drift %/round |", "|---|---|---|---|---|"]
    for app, d in (m.get("launch_per_app") or {}).items():
        drift = d["drift_pct_per_round"]
        L.append(f"| {app} | {_fmt(d['warm'])} | {_fmt(d['cold'])} | {d['failures']} | "
                 f"{'—' if drift is None else drift} |")
    L += ["", f"Background apps before: {', '.join(m.get('background_apps_before') or []) or 'none'}  ",
          f"Background apps after: {', '.join(m.get('background_apps_after') or []) or 'none'}  ",
          f"Started by the test: {', '.join(res.started_by_test) or 'none'} — closed again: "
          f"{', '.join(res.closed_by_teardown) or 'none'}  ",
          f"Teardown: {res.teardown or '—'} — **{'restored' if res.restored else 'NOT fully restored'}**", ""]
    if res.skipped:
        L += ["Skipped: " + "; ".join(res.skipped), ""]
    L += ["## Method and limits", "",
          "- Apps are opened with SDB `was_execute` (what a Home tile does) and the Home key is sent through the "
          "TV's remote-control channel. No human input.",
          "- **On screen** = the TV reports the app as `visible` (`:8001/api/v2/applications/<id>`, polled every "
          "100 ms). It can include the app's own splash screen, so content may appear a little later.",
          "- **Warm** = the app was already running (suspended) before the launch; **cold** = it was not.",
          "- Timings are wall-clock on the computer running qn85ctl (`measured:host`) against TV-reported state "
          "(`measured:tv-rest`). Causes in findings are inferences with the stated confidence.",
          f"- Targets (heuristic, not Samsung specs): warm ≤ {TH.warm_launch_good_ms:.0f} ms, "
          f"cold ≤ {TH.cold_launch_good_ms:.0f} ms, Home ≤ {TH.home_good_ms:.0f} ms, "
          f"round-trip p95 ≤ {TH.rtt_p95_slow_ms:.0f} ms.", ""]
    return "\n".join(L)


def write_report(label: str, res: RunResult, v: Verdict, model: str | None, out_dir: str | None = None) -> Path:
    d = cfgmod.reports_dir(out_dir)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    md = d / f"qn85ctl-e2e-{slug(label)}-{stamp}.md"
    md.write_text(markdown(label, res, v, model), encoding="utf-8")
    md.with_suffix(".json").write_text(json.dumps({"label": label, "result": res.to_dict(),
                                                    "verdict": v.to_dict()}, indent=2, ensure_ascii=False))
    return md
