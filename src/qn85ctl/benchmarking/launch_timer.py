"""Repeatable, honest benchmarks.

App scenarios: issue the launch, start a host stopwatch at dispatch, and let
the user press Enter when the app is visually ready (and optionally again when
it responds to the remote). Manual scenarios (cold start, HDMI switching,
returning Home) are pure user-driven stopwatches — no SDB operation exists to
switch inputs or power-cycle on this retail TV, and none is attempted.
"""

from __future__ import annotations

import re
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class Scenario:
    key: str
    title: str
    app_name: str | None  # resolved through inventory for launch scenarios
    start_prompt: str
    ready_prompt: str


SCENARIOS: dict[str, Scenario] = {s.key: s for s in [
    Scenario("cold-start", "Cold TV startup", None,
             "Turn the TV fully off (unplug ~30 s for a true cold start), then press Enter at the same moment you press Power.",
             "Press Enter when the Home bar is shown and responds to the remote."),
    Scenario("home", "Home screen responsiveness", None,
             "Press Enter at the same moment you press the Home button.",
             "Press Enter when the Home bar is fully drawn and navigable."),
    Scenario("return-home", "Return to Home from an app", None,
             "Open an app first. Press Enter at the same moment you press Home.",
             "Press Enter when the Home bar is navigable."),
    Scenario("hdmi-switch", "HDMI input switch", None,
             "Press Enter at the same moment you select the {input} input.",
             "Press Enter when the {input} picture appears."),
    Scenario("app", "App launch", "{name}", "", "Press Enter when {name}'s content is visible."),
]}


def slug(text: str) -> str:
    return re.sub(r"[\W_]+", "-", text.casefold()).strip("-")[:40] or "x"


def resolve_scenario(key: str, *, input_name: str | None = None, app_name: str | None = None) -> Scenario:
    """Instantiate a scenario. 'hdmi-switch' needs input_name; 'app' needs app_name."""
    base = SCENARIOS[key]
    if key == "hdmi-switch":
        if not input_name:
            raise ValueError("hdmi-switch needs --input (e.g. --input PS5)")
        return Scenario(f"hdmi:{slug(input_name)}", f"HDMI switch to {input_name}", None,
                        base.start_prompt.format(input=input_name), base.ready_prompt.format(input=input_name))
    if key == "app":
        if not app_name:
            raise ValueError("app needs --name (e.g. --name MEGOGO)")
        return Scenario(f"app:{slug(app_name)}", f"{app_name} launch", app_name, "",
                        base.ready_prompt.format(name=app_name))
    return base


@dataclass(slots=True)
class RunTiming:
    dispatch_ms: float | None = None
    wascmd_ms: int | None = None
    visual_ready_ms: float | None = None
    responsive_ms: float | None = None
    ok: bool = True
    notes: list[str] = field(default_factory=list)


def wait_enter(prompt: str, input_fn: Callable[[str], str] = input) -> bool:
    try:
        input_fn(prompt + " ")
        return True
    except (EOFError, KeyboardInterrupt):
        return False


def manual_stopwatch(
    scenario: Scenario,
    *,
    input_fn: Callable[[str], str] = input,
    clock: Callable[[], float] = time.perf_counter,
) -> RunTiming:
    if not wait_enter(scenario.start_prompt, input_fn):
        return RunTiming(ok=False, notes=["aborted before start"])
    t0 = clock()
    if not wait_enter(scenario.ready_prompt, input_fn):
        return RunTiming(ok=False, notes=["aborted before ready"])
    return RunTiming(visual_ready_ms=(clock() - t0) * 1000, notes=["user-driven stopwatch, includes reaction time"])


def timed_launch(
    launch_fn: Callable[[], object],
    scenario_prompt: str,
    *,
    measure_responsive: bool,
    input_fn: Callable[[str], str] = input,
    clock: Callable[[], float] = time.perf_counter,
) -> RunTiming:
    """launch_fn must return an object with .accepted, .dispatch_ms, .wascmd_ms."""
    t0 = clock()
    outcome = launch_fn()
    timing = RunTiming(dispatch_ms=outcome.dispatch_ms, wascmd_ms=outcome.wascmd_ms)
    if not outcome.accepted:
        timing.ok = False
        timing.notes.append("launch not acknowledged by was_execute")
        return timing
    if not wait_enter(scenario_prompt, input_fn):
        timing.ok = False
        timing.notes.append("aborted before visual-ready")
        return timing
    timing.visual_ready_ms = (clock() - t0) * 1000
    if measure_responsive and wait_enter("Press Enter when the app responds to a remote key press.", input_fn):
        timing.responsive_ms = (clock() - t0) * 1000
    return timing


@dataclass(frozen=True, slots=True)
class Stats:
    n: int
    mean: float
    median: float
    minimum: float
    maximum: float
    stdev: float

    def to_dict(self) -> dict:
        return {k: round(getattr(self, k), 1) if isinstance(getattr(self, k), float) else getattr(self, k)
                for k in ("n", "mean", "median", "minimum", "maximum", "stdev")}


def summarize(values: list[float | None]) -> Stats | None:
    v = [x for x in values if x is not None]
    if not v:
        return None
    return Stats(len(v), statistics.fmean(v), statistics.median(v), min(v), max(v),
                 statistics.stdev(v) if len(v) > 1 else 0.0)


def compare(baseline: Stats | None, latest: Stats | None) -> dict | None:
    """Median-based comparison. Negative delta = faster. Flags low sample sizes."""
    if not baseline or not latest:
        return None
    delta = latest.median - baseline.median
    pct = (delta / baseline.median * 100) if baseline.median else None
    noise = max(baseline.stdev, latest.stdev)
    return {
        "baseline_median": round(baseline.median, 1),
        "latest_median": round(latest.median, 1),
        "delta_ms": round(delta, 1),
        "delta_pct": round(pct, 1) if pct is not None else None,
        "significant": abs(delta) > 2 * noise and min(baseline.n, latest.n) >= 3,
        "note": "needs ≥3 runs per side and |Δ| > 2σ to count as a real change",
    }
