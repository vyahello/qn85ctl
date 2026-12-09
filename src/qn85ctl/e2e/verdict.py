"""Turn e2e samples into statistics, findings and a speed-up plan.

Thresholds are **heuristic targets for a smooth-feeling 2022 Samsung TV**, not
Samsung specifications. Measurements are facts; the cause attached to a
finding is an inference and is labelled with a confidence.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import asdict, dataclass, field

from qn85ctl.e2e.engine import BEHIND_HOME, UNANSWERED, RunResult, Sample


@dataclass(frozen=True, slots=True)
class Thresholds:
    warm_launch_good_ms: float = 1500
    warm_launch_slow_ms: float = 3000
    cold_launch_good_ms: float = 4000
    cold_launch_slow_ms: float = 8000
    home_good_ms: float = 1000
    home_slow_ms: float = 2000
    rtt_p95_slow_ms: float = 150
    inventory_slow_ms: float = 2500
    jitter_ratio: float = 1.8  # p95 / p50
    drift_pct_per_round: float = 2.0
    many_background_apps: int = 4


TH = Thresholds()


@dataclass(slots=True)
class Stats:
    n: int
    p50: float
    p95: float
    mean: float
    minimum: float
    maximum: float
    stdev: float

    def to_dict(self) -> dict:
        return {k: round(v, 1) if isinstance(v, float) else v for k, v in asdict(self).items()}


def stats(values: list[float]) -> Stats | None:
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    p95 = v[min(len(v) - 1, max(0, round(0.95 * (len(v) - 1))))]
    return Stats(len(v), statistics.median(v), p95, statistics.fmean(v), v[0], v[-1],
                 statistics.stdev(v) if len(v) > 1 else 0.0)


def drift_pct(samples: list[Sample]) -> float | None:
    """Least-squares slope of value vs round, as % of the median per round. Needs ≥8 rounds."""
    pts = [(s.round, s.value_ms) for s in samples if s.ok and s.value_ms is not None]
    if len({r for r, _ in pts}) < 8:
        return None
    xs, ys = zip(*pts, strict=True)
    slope = statistics.linear_regression(xs, ys).slope
    med = statistics.median(ys)
    return slope / med * 100 if med else None


@dataclass(slots=True)
class Finding:
    severity: str  # ok | info | warn | critical
    title: str
    evidence: str
    recommendation: str = ""
    confidence: str = "measured"  # measured | medium | low (for the inferred cause)


@dataclass
class Verdict:
    grade: str  # FAST | ACCEPTABLE | SLOW | DEGRADED | INCONCLUSIVE
    summary: str
    findings: list[Finding] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    playbook: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["findings"] = [asdict(f) for f in self.findings]
        return d


# --------------------------------------------------------------------------- speed-up playbook
RESTART = ("Restart the TV fully — hold the remote's Power button until the TV restarts (or unplug it for 30 s). "
           "Normal 'off' is standby and keeps suspended apps in memory.")
SMART_FEATURES = ("Turn off background Smart Hub features: Settings > General > Smart Features > "
                  "Autorun Smart Hub / Autorun Last App; Settings > General > Terms & Privacy > "
                  "Viewing Information Services and Interest-Based Ads; voice wake-up if unused.")
APP_CACHE = ("Clear the app's cache: Settings > Support > Device Care > Manage Storage > select the app > "
             "View Details > Clear Cache. Also update it (Apps > Settings > Auto Update).")
NETWORK = ("Check the network path: prefer the wired connection, reboot the router, and avoid heavy LAN "
           "transfers during testing.")
IDLE = ("The TV was busy in the background (often app/firmware auto-updates or content sync right after power-on). "
        "Wait 5–10 minutes after switching on and re-run; consider Settings > Support > Software Update > "
        "Auto Update scheduling.")
REINSTALL = "Reinstall the app that failed to appear (Apps > select app > Delete, then install again)."


def build_verdict(res: RunResult, th: Thresholds = TH) -> Verdict:
    by: dict[str, list[Sample]] = defaultdict(list)
    for s in res.samples:
        by[s.scenario].append(s)
    findings: list[Finding] = []
    metrics: dict = {}
    play: list[str] = []

    def vals(xs):
        return [s.value_ms for s in xs if s.ok and s.value_ms is not None]

    # -- platform responsiveness ------------------------------------------------
    for key, label in (("sdb_rtt", "SDB round trip"), ("rest_rtt", "TV REST round trip")):
        st = stats(vals(by[key]))
        metrics[key] = st.to_dict() if st else None
        fails = sum(not s.ok for s in by[key])
        if st and st.p95 > th.rtt_p95_slow_ms:
            findings.append(Finding("warn", f"{label} is slow or jittery",
                                    f"p50 {st.p50:.0f} ms, p95 {st.p95:.0f} ms (target p95 ≤ {th.rtt_p95_slow_ms:.0f} ms)",
                                    NETWORK, "medium"))
            play.append(NETWORK)
        if fails:
            findings.append(Finding("warn", f"{label} failures", f"{fails}/{len(by[key])} requests failed",
                                    NETWORK, "medium"))
    inv = stats(vals(by["inventory_read"]))
    metrics["inventory_read"] = inv.to_dict() if inv else None
    if inv and inv.p50 > th.inventory_slow_ms:
        findings.append(Finding("warn", "The TV answers system queries slowly",
                                f"reading the app list took {inv.p50:.0f} ms median (target ≤ {th.inventory_slow_ms:.0f} ms)",
                                IDLE, "low"))
        play.append(IDLE)

    # -- background load --------------------------------------------------------
    bg = res.background_before
    metrics["background_apps_before"] = bg
    metrics["background_apps_after"] = res.background_after
    if len(bg) >= th.many_background_apps:
        findings.append(Finding("info", f"{len(bg)} apps were kept running in the background",
                                "running before the test: " + ", ".join(bg)
                                + ". Suspended apps keep RAM allocated; that is normal on Tizen but adds memory pressure.",
                                RESTART, "medium"))

    # -- launches ---------------------------------------------------------------
    launches = by["launch"]
    per_app: dict[str, dict] = {}
    warm_all, cold_all = [], []
    for title in dict.fromkeys(s.app for s in launches):
        xs = [s for s in launches if s.app == title]
        warm = [s for s in xs if s.warm]
        cold = [s for s in xs if s.warm is False]
        w, c = stats(vals(warm)), stats(vals(cold))
        warm_all += vals(warm)
        cold_all += vals(cold)
        failed = [s for s in xs if not s.ok and "already on screen" not in s.note
                  and UNANSWERED not in s.note and not s.note.startswith("step error")]
        unconfirmed = [s for s in xs if not s.ok and (UNANSWERED in s.note or s.note.startswith("step error"))]
        if unconfirmed:
            findings.append(Finding("info", f"{title}: launch couldn't be confirmed",
                                    f"{len(unconfirmed)}/{len(xs)}: " + "; ".join(sorted({s.note for s in unconfirmed})),
                                    "Not counted against the app. Re-run; if it repeats, the TV's status endpoint "
                                    "is unreliable for this app.", "measured"))
        d = drift_pct(warm)  # cold launches are a different population; mixing them hides the trend
        per_app[title] = {"warm": w.to_dict() if w else None, "cold": c.to_dict() if c else None,
                          "failures": len(failed), "drift_pct_per_round": round(d, 2) if d is not None else None}
        if failed:
            findings.append(Finding("critical", f"{title} failed to come on screen",
                                    f"{len(failed)}/{len(xs)} launches: " + "; ".join(sorted({s.note for s in failed})),
                                    REINSTALL, "medium"))
            play.append(REINSTALL)
        if w and w.p50 > th.warm_launch_slow_ms:
            findings.append(Finding("warn", f"{title}: slow to resume",
                                    f"warm (already running) launch p50 {w.p50:.0f} ms (target ≤ {th.warm_launch_good_ms:.0f} ms)",
                                    RESTART, "medium"))
            play.append(RESTART)
        if c and c.p50 > th.cold_launch_slow_ms:
            findings.append(Finding("warn", f"{title}: slow cold start",
                                    f"cold launch p50 {c.p50:.0f} ms (target ≤ {th.cold_launch_good_ms:.0f} ms)",
                                    APP_CACHE, "low"))
            play.append(APP_CACHE)
        if w and w.n >= 5 and w.p50 and w.p95 / w.p50 > th.jitter_ratio:
            findings.append(Finding("warn", f"{title}: inconsistent launch time",
                                    f"p95 {w.p95:.0f} ms is {w.p95 / w.p50:.1f}× the median {w.p50:.0f} ms",
                                    SMART_FEATURES, "low"))
            play.append(SMART_FEATURES)
        if d is not None and d > th.drift_pct_per_round:
            findings.append(Finding("warn", f"{title}: gets slower with use",
                                    f"launch time grows {d:.1f}% per round across the soak test",
                                    RESTART + " If it helps, repeat it weekly.", "medium"))
            play.append(RESTART)
    metrics["launch_per_app"] = per_app
    wa, ca = stats(warm_all), stats(cold_all)
    metrics["launch_warm_all"] = wa.to_dict() if wa else None
    metrics["launch_cold_all"] = ca.to_dict() if ca else None
    if wa and ca and wa.n and ca.n:
        findings.append(Finding("info", "Warm vs cold start",
                                f"apps already in memory appear in {wa.p50:.0f} ms median; from scratch in {ca.p50:.0f} ms",
                                "", "measured"))
    if wa and len([1 for f in findings if "slow to resume" in f.title]) >= 2:
        findings.append(Finding("warn", "Several apps resume slowly — system-wide, not one app",
                                "two or more apps exceed the warm-launch target", SMART_FEATURES, "medium"))
        play.append(SMART_FEATURES)

    # -- Home -------------------------------------------------------------------
    hs = stats(vals(by["return_home"]))
    metrics["return_home"] = hs.to_dict() if hs else None
    hfail = [s for s in by["return_home"] if not s.ok and s.note != BEHIND_HOME]
    behind = sorted({s.app for s in by["return_home"] if s.note == BEHIND_HOME})
    if behind:
        findings.append(Finding("info", "Home timing not measurable for some apps",
                                f"{', '.join(behind)}: the TV keeps reporting them as visible behind the Home screen "
                                "(a TV reporting quirk; Home itself works)", "", "measured"))
    if hs and hs.p50 > th.home_slow_ms:
        findings.append(Finding("warn", "Home is slow to take over",
                                f"Home key → app off screen p50 {hs.p50:.0f} ms (target ≤ {th.home_good_ms:.0f} ms)",
                                SMART_FEATURES, "medium"))
        play.append(SMART_FEATURES)
    if hfail:
        findings.append(Finding("warn", "Home key didn't always take effect",
                                f"{len(hfail)}/{len(by['return_home'])} presses", RESTART, "low"))
    if not res.has_remote:
        findings.append(Finding("info", "Home-key timing not measured",
                                "the remote-control channel isn't paired (`qn85ctl remote pair`)", "", "measured"))

    metrics["teardown"] = res.teardown
    metrics["restored"] = res.restored
    metrics["closed_by_teardown"] = res.closed_by_teardown
    metrics["left_running"] = res.left_running
    if res.teardown and not res.restored:
        findings.append(Finding("info", "TV not fully restored to its starting state", res.teardown, "", "measured"))

    # -- grade ------------------------------------------------------------------
    n_launch_ok = len(vals(launches))
    sev = [f.severity for f in findings]
    if n_launch_ok == 0:
        grade, summary = "INCONCLUSIVE", "No successful launch was measured."
    elif "critical" in sev:
        grade, summary = "DEGRADED", "At least one app failed to come on screen."
    elif sev.count("warn") >= 2:
        grade, summary = "SLOW", "Several measurements are outside the targets."
    elif sev.count("warn") == 1:
        grade, summary = "ACCEPTABLE", "One measurement is outside the targets."
    else:
        grade, summary = "FAST", "All measurements are within the targets."
    if res.aborted:
        summary += f" (run {res.aborted}; partial data)"
    if not findings or all(f.severity in {"ok", "info"} for f in findings):
        findings.append(Finding("ok", "No performance problem detected", "all measured values within targets"))
    # de-duplicate the playbook, keep first-seen order
    return Verdict(grade, summary, findings, metrics, list(dict.fromkeys(play)))
