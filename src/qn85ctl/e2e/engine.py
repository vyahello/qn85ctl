"""Unattended end-to-end performance scenarios.

What a person does, automated:

  * open an app (SDB `was_execute` — the same request the Home tile sends);
  * see it appear — the TV's own window state (`visible` from
    GET :8001/api/v2/applications/<id>) is polled every ~100 ms;
  * press Home to leave it (remote-control channel, if paired);
  * repeat across apps and rounds, at a human pace.

All timings are host-measured wall-clock (`measured:host`) against TV-reported
state (`measured:tv-rest`). "Visible" means the app owns the screen — this can
include its own splash screen, so it is a lower bound on "content ready".

The engine talks to the TV only through a `Driver` (see live.py); tests use a
simulated TV, so nothing here touches hardware by itself.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Protocol

from qn85ctl.discovery.rest import AppStatus

UNANSWERED = "the TV never reported the app's state"
# Seen on the QN85B (confirmed by eye): after Home, Browser/Apple TV/MEGOGO keep reporting visible=true while the
# Home screen is on top of them. For those apps "visible" can't tell us when Home has taken over.
BEHIND_HOME = "the TV keeps reporting this app as visible behind the Home screen; Home timing not measurable"


class Driver(Protocol):
    has_remote: bool

    def launch(self, tizen_id: str) -> tuple[bool, float]: ...  # (accepted, dispatch_ms)
    def status(self, status_id: str) -> AppStatus | None: ...
    def press(self, key: str) -> None: ...
    def close(self, status_id: str) -> bool: ...  # mutating; teardown only, for apps the test started
    def sdb_rtt(self) -> float | None: ...
    def rest_rtt(self) -> float | None: ...
    def inventory_read(self) -> float | None: ...


@dataclass(slots=True)
class Target:
    title: str
    tizen_id: str
    status_id: str


@dataclass(slots=True)
class Sample:
    scenario: str  # sdb_rtt | rest_rtt | inventory_read | launch | return_home
    value_ms: float | None
    ok: bool = True
    app: str | None = None
    warm: bool | None = None  # launch: was the app already running (suspended) before?
    round: int = 0
    note: str = ""


@dataclass(slots=True)
class SuiteConfig:
    name: str
    latency_samples: int
    inventory_reads: int
    rounds: int  # round-robin passes over all target apps
    pace_s: float = 2.0  # pause between actions, like a person
    launch_timeout_s: float = 20.0
    home_timeout_s: float = 8.0
    poll_s: float = 0.1

    def describe(self, n_apps: int, has_remote: bool) -> list[str]:
        steps = [
            f"{self.latency_samples}× SDB round trip and {self.latency_samples}× TV REST round trip (read-only)",
            f"{self.inventory_reads}× read the app inventory (read-only; measures how busy the TV is)",
            "snapshot which apps the TV keeps running in the background (read-only)",
            f"{self.rounds} round(s) × {n_apps} app(s): "
            + ("press Home → " if has_remote else "")
            + "launch the app → wait until it is on screen"
            + (" → press Home → wait until it has left the screen" if has_remote else ""),
        ]
        if has_remote:
            steps.append("finish by pressing Home")
        est = self.rounds * n_apps * (self.pace_s * (2 if has_remote else 1) + 4) + self.latency_samples * 0.2
        steps.append(f"estimated duration: ~{max(1, round(est / 60))} min")
        return steps


SUITES: dict[str, SuiteConfig] = {
    "smoke": SuiteConfig("smoke", latency_samples=10, inventory_reads=1, rounds=1),
    "standard": SuiteConfig("standard", latency_samples=30, inventory_reads=3, rounds=5),
    "soak": SuiteConfig("soak", latency_samples=30, inventory_reads=3, rounds=20, pace_s=1.5),
}


@dataclass
class RunResult:
    suite: str
    targets: list[Target]
    samples: list[Sample] = field(default_factory=list)
    background_before: list[str] = field(default_factory=list)
    background_after: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    has_remote: bool = False
    aborted: str | None = None
    home_sticky: list[str] = field(default_factory=list)  # Tizen ids reported visible behind Home (learned)
    start_note: str = ""
    teardown: str = ""
    foreground_before: str | None = None  # app on screen when the test started (None = Home/TV/HDMI)
    started_by_test: list[str] = field(default_factory=list)  # apps the test started (closed again in teardown)
    closed_by_teardown: list[str] = field(default_factory=list)
    left_running: list[str] = field(default_factory=list)  # started by the test and could not be closed
    restored: bool = False  # TV back in its starting state (as far as qn85ctl can observe)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["targets"] = [asdict(t) for t in self.targets]
        return d


class Runner:
    def __init__(self, driver: Driver, cfg: SuiteConfig, *, log: Callable[[str], None] = print,
                 clock: Callable[[], float] = time.perf_counter, sleep: Callable[[float], None] = time.sleep,
                 known_sticky: set[str] | None = None):
        self.d, self.cfg, self.log, self.clock, self.sleep = driver, cfg, log, clock, sleep
        self.sticky: set[str] = set(known_sticky or ())  # Tizen ids that stay "visible" behind Home

    # ---------------------------------------------------------------- building blocks
    def _wait_visible(self, t: Target, want: bool, t0: float, timeout_s: float) -> tuple[float | None, int, int]:
        """Poll until visible == want. Returns (ms or None, polls, polls the TV didn't answer)."""
        polls = misses = 0
        while self.clock() - t0 < timeout_s:
            st = self.d.status(t.status_id)
            polls += 1
            if st is None:
                misses += 1
            elif st.visible is want:
                return (self.clock() - t0) * 1000, polls, misses
            self.sleep(self.cfg.poll_s)
        return None, polls, misses

    @staticmethod
    def _timeout_note(what: str, polls: int, misses: int) -> str:
        if polls and misses == polls:
            return f"{what}; {UNANSWERED} ({misses}/{polls} status checks)"
        return what + (f" ({misses}/{polls} status checks unanswered)" if misses else "")

    def measure_launch(self, t: Target, rnd: int) -> Sample:
        before = self.d.status(t.status_id)
        if before is not None and before.visible:
            return Sample("launch", None, False, t.title, before.running, rnd, "already on screen; run skipped")
        warm = before.running if before is not None else None
        t0 = self.clock()
        accepted, dispatch_ms = self.d.launch(t.tizen_id)
        if not accepted:
            return Sample("launch", None, False, t.title, warm, rnd, "launch not acknowledged by the TV")
        ms, polls, misses = self._wait_visible(t, True, t0, self.cfg.launch_timeout_s)
        if ms is None:
            return Sample("launch", None, False, t.title, warm, rnd, self._timeout_note(
                f"not on screen within {self.cfg.launch_timeout_s:.0f} s", polls, misses))
        return Sample("launch", ms, True, t.title, warm, rnd, f"dispatch {dispatch_ms:.0f} ms")

    def measure_home(self, t: Target, rnd: int) -> Sample:
        t0 = self.clock()
        self.d.press("KEY_HOME")
        ms, polls, misses = self._wait_visible(t, False, t0, self.cfg.home_timeout_s)
        if ms is None:
            return Sample("return_home", None, False, t.title, None, rnd, self._timeout_note(
                f"still on screen {self.cfg.home_timeout_s:.0f} s after Home", polls, misses))
        return Sample("return_home", ms, True, t.title, None, rnd)

    def background(self, targets: list[Target]) -> list[str]:
        out = []
        for t in targets:
            st = self.d.status(t.status_id)
            if st is not None and st.running:
                out.append(t.title)
        return out

    # ---------------------------------------------------------------- suite
    def run(self, targets: list[Target], extra_watch: list[Target] | None = None) -> RunResult:
        res = RunResult(self.cfg.name, targets, has_remote=self.d.has_remote)
        watch = targets + (extra_watch or [])
        try:
            self.log("latency: SDB and TV REST round trips")
            for _ in range(self.cfg.latency_samples):
                v = self.d.sdb_rtt()
                res.samples.append(Sample("sdb_rtt", v, v is not None))
                v = self.d.rest_rtt()
                res.samples.append(Sample("rest_rtt", v, v is not None))
            self.log("load: reading the app inventory")
            for _ in range(self.cfg.inventory_reads):
                v = self.d.inventory_read()
                res.samples.append(Sample("inventory_read", v, v is not None))
            res.background_before = self.background(watch)
            fg = next((t for t in watch if (st := self.d.status(t.status_id)) and st.visible), None)
            if fg is not None and fg.tizen_id in self.sticky:
                res.start_note = (f"{fg.title} was reported visible, but the TV reports it that way even behind "
                                  "the Home screen; the start screen is treated as Home")
            else:
                res.foreground_before = fg.title if fg else None
            self.log(f"background: {len(res.background_before)} app(s) running before the test: "
                     + (", ".join(res.background_before) or "none"))
            for rnd in range(1, self.cfg.rounds + 1):
                for t in targets:
                    try:
                        if self.d.has_remote:
                            self.d.press("KEY_HOME")
                            self.sleep(self.cfg.pace_s)
                        s = self.measure_launch(t, rnd)
                    except Exception as e:  # noqa: BLE001 — one bad step must not end the whole run
                        s = Sample("launch", None, False, t.title, None, rnd, f"step error: {type(e).__name__}: {e}")
                    res.samples.append(s)
                    self.log(f"round {rnd}/{self.cfg.rounds} {t.title}: "
                             + (f"on screen in {s.value_ms:.0f} ms ({'warm' if s.warm else 'cold'})" if s.ok
                                else f"FAILED — {s.note}"))
                    self.sleep(self.cfg.pace_s)
                    if self.d.has_remote and s.ok:
                        try:
                            h = self.measure_home(t, rnd)
                        except Exception as e:  # noqa: BLE001
                            h = Sample("return_home", None, False, t.title, None, rnd,
                                       f"step error: {type(e).__name__}: {e}")
                        res.samples.append(h)
                        self.sleep(self.cfg.pace_s / 2)
        except KeyboardInterrupt:
            res.aborted = "interrupted by user"
        finally:
            self._learn_behind_home(res)
            res.teardown = self.teardown(targets, watch, res)
        res.home_sticky = sorted(self.sticky)
        res.background_after = self.background(watch)
        return res

    def _learn_behind_home(self, res: RunResult) -> None:
        """If Home demonstrably worked in this run, a Home timeout means 'reported behind Home', not a failure."""
        homes = [s for s in res.samples if s.scenario == "return_home"]
        if not any(s.ok for s in homes):
            return  # no proof the key works; keep timeouts as failures
        by_title = {t.title: t for t in res.targets}
        for s in homes:
            if not s.ok and s.note.startswith("still on screen") and UNANSWERED not in s.note:
                s.note = BEHIND_HOME
                if s.app in by_title:
                    self.sticky.add(by_title[s.app].tizen_id)

    def _sticky_titles(self, watch: list[Target]) -> set[str]:
        return {t.title for t in watch if t.tizen_id in self.sticky}

    def teardown(self, targets: list[Target], watch: list[Target], res: RunResult) -> str:
        """Restore the TV to how the test found it. Never raises.

        1. Home (verified);  2. close only the apps the test started (verified each);
        3. bring back the app that was on screen before the test, if any.
        """
        parts = [self._home(targets, self._sticky_titles(watch))]
        try:
            before = set(res.background_before)
            for t in watch:
                st = self.d.status(t.status_id)
                if t.title in before or st is None or not st.running:
                    continue
                res.started_by_test.append(t.title)
                if self._close(t):
                    res.closed_by_teardown.append(t.title)
                else:
                    res.left_running.append(t.title)
            if res.started_by_test:
                parts.append(f"closed {len(res.closed_by_teardown)}/{len(res.started_by_test)} app(s) the test started"
                             + (f" (could not close: {', '.join(res.left_running)})" if res.left_running else ""))
            fg = next((t for t in watch if t.title == res.foreground_before), None)
            fg_ok = True
            if fg is not None:
                self.d.launch(fg.tizen_id)
                ms, _, _ = self._wait_visible(fg, True, self.clock(), self.cfg.launch_timeout_s)
                fg_ok = ms is not None
                parts.append(f"{fg.title} back on screen" if fg_ok else f"could not bring {fg.title} back on screen")
            # Restored = the end state matches the start state, judged by what the TV reports:
            # same app on screen (or none), and nothing the test started still running.
            expected = [res.foreground_before] if res.foreground_before else []
            sticky = self._sticky_titles(watch)
            on_now = [t.title for t in watch if (st := self.d.status(t.status_id)) and st.visible
                      and (t.title not in sticky or t.title in expected)]
            res.restored = not res.left_running and fg_ok and on_now == expected
            if not res.restored and on_now != expected:
                parts.append(f"on screen now: {', '.join(on_now) or 'no app'}; "
                             f"at start: {res.foreground_before or 'no app'}")
        except Exception as e:  # noqa: BLE001
            parts.append(f"teardown error: {type(e).__name__}: {e}")
        return "; ".join(parts)

    def _close(self, t: Target) -> bool:
        if not self.d.close(t.status_id):
            return False
        t0 = self.clock()
        while self.clock() - t0 < 5.0:
            st = self.d.status(t.status_id)
            if st is not None and not st.running:
                return True
            self.sleep(self.cfg.poll_s * 3)
        return False

    def _home(self, targets: list[Target], sticky: set[str] = frozenset()) -> str:
        if not self.d.has_remote:
            return "left on screen (remote not paired, Home not pressed)"
        try:
            for attempt in (1, 2):
                self.d.press("KEY_HOME")
                t0 = self.clock()
                while self.clock() - t0 < self.cfg.home_timeout_s:
                    on = [t.title for t in targets if (st := self.d.status(t.status_id)) and st.visible]
                    if not on:
                        return "returned to Home (verified: no tested app on screen)" + (
                            " after a second Home press" if attempt == 2 else "")
                    if all(x in sticky for x in on):
                        return (f"returned to Home (key sent; the TV keeps reporting {', '.join(on)} as visible "
                                "behind the Home screen)")
                    self.sleep(self.cfg.poll_s * 3)
            return f"Home pressed twice but still on screen: {', '.join(on)}"
        except Exception as e:  # noqa: BLE001
            return f"teardown error: {type(e).__name__}: {e}"


def resolve_targets(apps: list, status_fn: Callable[[str], AppStatus | None]) -> tuple[list[Target], list[str]]:
    """Pick, per app, an id the TV's status endpoint answers for (store id first, then Tizen id)."""
    targets, skipped = [], []
    for a in apps:
        sid = next((i for i in (a.app_id, a.tizen_id) if i and status_fn(i) is not None), None)
        if sid is None:
            skipped.append(f"{a.title}: the TV's status endpoint doesn't answer for this app")
        else:
            targets.append(Target(a.title, a.tizen_id, sid))
    return targets, skipped
