"""Offline tests for the unattended e2e engine, verdict, results and remote-control client.

A simulated TV models what the real one reports: per-app running/visible state,
launch latency (warm vs cold), Home-key latency, and failures.
"""

import dataclasses
import io
import json

import pytest

from qn85ctl.core.db import SCHEMA_VERSION, Store
from qn85ctl.discovery.rest import AppStatus, fetch_app_status
from qn85ctl.e2e.engine import SUITES, Runner, Sample, SuiteConfig, Target, resolve_targets
from qn85ctl.e2e.results import markdown, save, write_report
from qn85ctl.e2e.verdict import build_verdict, drift_pct, stats
from qn85ctl.remote.control import (
    SAFE_KEYS,
    RemoteError,
    _check_host,
    accept_key,
    decode_frame,
    encode_frame,
    key_command,
)


# --------------------------------------------------------------------------- simulated TV
class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeTv:
    """Apps become visible `warm_ms`/`cold_ms` after launch; Home hides them after `home_ms`."""

    def __init__(self, clock, apps, *, warm_ms=800, cold_ms=3000, home_ms=400, has_remote=True,
                 running=(), never_visible=(), reject=(), slowdown_ms_per_launch=0.0):
        self.clock, self.has_remote = clock, has_remote
        self.apps = {a: {"running": a in running, "visible_at": None, "hidden_at": None} for a in apps}
        self.warm_ms, self.cold_ms, self.home_ms = warm_ms, cold_ms, home_ms
        self.never_visible, self.reject = set(never_visible), set(reject)
        self.slowdown, self.launches = slowdown_ms_per_launch, 0
        self.keys = []

    def _visible(self, a):
        st = self.apps[a]
        now = self.clock() * 1000
        if st["visible_at"] is None or now < st["visible_at"]:
            return False
        return not (st["hidden_at"] is not None and now >= st["hidden_at"])

    def launch(self, tid):
        if tid in self.reject:
            return False, 30.0
        self.launches += 1
        now = self.clock() * 1000
        for other, st in self.apps.items():  # whatever was on screen goes to the background
            if other != tid and self._visible(other):
                st["hidden_at"] = now
        st = self.apps[tid]
        delay = (self.warm_ms if st["running"] else self.cold_ms) + self.slowdown * self.launches
        st["running"] = True
        st["visible_at"] = None if tid in self.never_visible else now + delay
        st["hidden_at"] = None
        return True, 30.0

    def status(self, sid):
        if sid not in self.apps:
            return None
        return AppStatus(sid, self.apps[sid]["running"], self._visible(sid), 20.0)

    def close(self, sid):
        self.closed = getattr(self, "closed", []) + [sid]
        st = self.apps[sid]
        st["running"], st["visible_at"], st["hidden_at"] = False, None, None
        return True

    def press(self, key):
        assert key in SAFE_KEYS
        self.keys.append(key)
        if key == "KEY_HOME":
            now = self.clock() * 1000
            for a, st in self.apps.items():
                if self._visible(a):
                    st["hidden_at"] = now + self.home_ms

    def sdb_rtt(self):
        return 20.0

    def rest_rtt(self):
        return 25.0

    def inventory_read(self):
        return 900.0


def run_suite(tv, clock, targets, cfg=None):
    cfg = cfg or SuiteConfig("t", latency_samples=3, inventory_reads=1, rounds=2, pace_s=0.5)
    return Runner(tv, cfg, log=lambda m: None, clock=clock, sleep=clock.sleep).run(targets)


T = [Target("YouTube", "yt", "yt"), Target("Netflix", "nf", "nf")]


# --------------------------------------------------------------------------- engine
def test_cold_then_warm_launches_measured_from_tv_visibility():
    clock = Clock()
    tv = FakeTv(clock, ["yt", "nf"], warm_ms=800, cold_ms=3000)
    res = run_suite(tv, clock, T)
    launches = [s for s in res.samples if s.scenario == "launch"]
    assert [s.warm for s in launches] == [False, False, True, True]
    assert all(s.ok for s in launches)
    cold, warm = launches[0].value_ms, launches[2].value_ms
    assert 3000 <= cold < 3200 and 800 <= warm < 1000  # poll granularity is 100 ms
    homes = [s for s in res.samples if s.scenario == "return_home"]
    assert len(homes) == 4 and all(399 <= s.value_ms < 600 for s in homes)
    assert tv.keys[-1] == "KEY_HOME"


def test_background_snapshot_counts_running_apps():
    clock = Clock()
    tv = FakeTv(clock, ["yt", "nf", "x"], running=("yt", "x"))
    res = Runner(tv, SuiteConfig("t", 1, 1, 1), log=lambda m: None, clock=clock, sleep=clock.sleep).run(
        T, extra_watch=[Target("X", "x", "x")])
    assert sorted(res.background_before) == ["X", "YouTube"]
    assert sorted(res.background_after) == ["X", "YouTube"]  # Netflix was started by the test and closed again


def test_without_remote_launches_alternate_and_no_keys_sent():
    clock = Clock()
    tv = FakeTv(clock, ["yt", "nf"], has_remote=False)
    res = run_suite(tv, clock, T)
    assert not tv.keys
    assert not [s for s in res.samples if s.scenario == "return_home"]
    assert all(s.ok for s in res.samples if s.scenario == "launch")


def test_timeout_and_rejection_are_failures_not_numbers():
    clock = Clock()
    tv = FakeTv(clock, ["yt", "nf"], never_visible=("yt",), reject=("nf",))
    cfg = SuiteConfig("t", 1, 1, 1, pace_s=0.1, launch_timeout_s=2)
    res = run_suite(tv, clock, T, cfg)
    yt, nf = [s for s in res.samples if s.scenario == "launch"]
    assert not yt.ok and yt.value_ms is None and "not on screen" in yt.note
    assert not nf.ok and nf.value_ms is None and "not acknowledged" in nf.note


def test_resolve_targets_prefers_store_id_and_skips_unknown():
    class A:
        def __init__(self, title, app_id, tizen_id):
            self.title, self.app_id, self.tizen_id = title, app_id, tizen_id

    known = {"111", "b.tizen"}
    targets, skipped = resolve_targets(
        [A("Y", "111", "y.tizen"), A("B", "222", "b.tizen"), A("N", "333", "n.tizen")],
        lambda i: AppStatus(i, True, False, 1) if i in known else None)
    assert [(t.title, t.status_id) for t in targets] == [("Y", "111"), ("B", "b.tizen")]
    assert len(skipped) == 1 and skipped[0].startswith("N:")


def test_suites_are_not_mutated_by_overrides():
    before = SUITES["standard"].rounds
    dataclasses.replace(SUITES["standard"]).rounds = 99
    assert SUITES["standard"].rounds == before


# --------------------------------------------------------------------------- verdict
def test_fast_tv_gets_fast_verdict_without_playbook():
    clock = Clock()
    v = build_verdict(run_suite(FakeTv(clock, ["yt", "nf"], warm_ms=700, cold_ms=2500), clock, T))
    assert v.grade == "FAST" and not v.playbook
    assert v.metrics["launch_warm_all"]["n"] == 2


def test_slow_resume_on_several_apps_points_to_restart_and_smart_features():
    clock = Clock()
    cfg = SuiteConfig("t", 3, 1, rounds=5, pace_s=0.5)
    v = build_verdict(run_suite(FakeTv(clock, ["yt", "nf"], warm_ms=4200, cold_ms=5000), clock, T, cfg))
    assert v.grade == "SLOW"
    titles = " | ".join(f.title for f in v.findings)
    assert "YouTube: slow to resume" in titles and "system-wide" in titles
    assert any("Restart the TV" in p for p in v.playbook) and any("Smart Features" in p for p in v.playbook)


def test_failure_is_degraded():
    clock = Clock()
    cfg = SuiteConfig("t", 1, 1, 1, launch_timeout_s=5)
    v = build_verdict(run_suite(FakeTv(clock, ["yt", "nf"], never_visible=("nf",)), clock, T, cfg))
    assert v.grade == "DEGRADED"
    assert any(f.severity == "critical" and "Netflix" in f.title for f in v.findings)


def test_soak_detects_slowdown_over_use():
    clock = Clock()
    cfg = SuiteConfig("soak", 1, 1, rounds=10, pace_s=0.2)
    v = build_verdict(run_suite(FakeTv(clock, ["yt", "nf"], slowdown_ms_per_launch=60), clock, T, cfg))
    assert any("gets slower with use" in f.title for f in v.findings)
    assert v.metrics["launch_per_app"]["YouTube"]["drift_pct_per_round"] > 2


def test_no_launch_data_is_inconclusive():
    from qn85ctl.e2e.engine import RunResult

    assert build_verdict(RunResult("t", [])).grade == "INCONCLUSIVE"


def test_stats_and_drift_helpers():
    s = stats([100, 200, 300, 400, None])
    assert s.n == 4 and s.p50 == 250 and s.maximum == 400
    assert stats([]) is None
    assert drift_pct([Sample("launch", 1000, round=r) for r in range(1, 5)]) is None  # too few rounds
    flat = [Sample("launch", 1000, round=r) for r in range(1, 11)]
    assert abs(drift_pct(flat)) < 1e-9


# --------------------------------------------------------------------------- results
def test_save_writes_run_and_comparable_benchmarks_and_report(tmp_path):
    clock = Clock()
    res = run_suite(FakeTv(clock, ["yt", "nf"]), clock, T)
    v = build_verdict(res)
    with Store(tmp_path / "x.db") as st:
        rid = save(st, "tv:26101", "baseline", res, v)
        assert st.e2e_runs("baseline")[0]["id"] == rid
        scen = {r["scenario"] for r in st.benchmarks(label="baseline")}
        assert {"e2e:launch:youtube:cold", "e2e:launch:youtube:warm", "e2e:return_home:netflix"} <= scen
    md = markdown("baseline", res, v, "QE55QN85BAUXUA")
    assert "## Verdict: **FAST**" in md and "| YouTube |" in md and "visible" in md
    p = write_report("baseline", res, v, "M", str(tmp_path / "rep"))
    assert p.exists() and json.loads(p.with_suffix(".json").read_text())["verdict"]["grade"] == "FAST"


def test_db_migrates_v1_to_v2(tmp_path):
    import sqlite3

    from qn85ctl.core.db import SCHEMA

    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.executescript(SCHEMA)
    c.execute("PRAGMA user_version=1")
    c.commit()
    c.close()
    with Store(path) as st:
        assert st.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 2
        assert st.e2e_runs() == []


def _store_run(label, warm_ms):
    clock = Clock()
    cfg = SuiteConfig("t", 3, 1, rounds=4, pace_s=0.5)
    res = run_suite(FakeTv(clock, ["yt", "nf"], warm_ms=warm_ms), clock, T, cfg)
    with Store() as st:
        save(st, "tv", label, res, build_verdict(res))


def test_cli_history_show_compare(capsys):
    from qn85ctl.cli import main

    _store_run("before", 2500)
    _store_run("after", 900)
    assert main(["e2e", "history"]) == 0
    assert main(["e2e", "show", "--label", "after"]) == 0
    assert main(["e2e", "compare", "before", "after"]) == 0
    out = capsys.readouterr().out
    assert "before" in out and "faster" in out and "FAST" in out


def test_cli_compare_unknown_label_is_friendly(capsys):
    from qn85ctl.cli import main

    assert main(["e2e", "compare", "nope", "nada"]) == 2


# --------------------------------------------------------------------------- REST app status
class _Resp(io.BytesIO):
    def __init__(self, body, status=200):
        super().__init__(body)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_fetch_app_status_parses_and_rejects_bad_ids():
    body = b'{"id":"111299001912","name":"YouTube","running":true,"version":"2.1","visible":false}'
    st = fetch_app_status("192.168.1.50", "111299001912", opener=lambda u, timeout: _Resp(body))
    assert st.running is True and st.visible is False
    assert fetch_app_status("192.168.1.50", "x", opener=lambda u, timeout: _Resp(b'{"code":404}')) is None

    def boom(u, timeout):
        raise TimeoutError

    assert fetch_app_status("192.168.1.50", "x", opener=boom) is None
    with pytest.raises(ValueError):
        fetch_app_status("192.168.1.50", "../../etc")
    with pytest.raises(ValueError):
        fetch_app_status("tv.example.com", "x")


# --------------------------------------------------------------------------- remote control
def test_key_allowlist_refuses_dangerous_keys():
    assert json.loads(key_command("KEY_HOME"))["params"]["DataOfCmd"] == "KEY_HOME"
    for k in ("KEY_POWER", "KEY_POWEROFF", "KEY_MUTE", "KEY_VOLUP", "KEY_INFO", "KEY_MENU", "KEY_FACTORY", "KEY_1",
              "KEY_SOURCE"):
        with pytest.raises(RemoteError):
            key_command(k)


def test_ws_frames_roundtrip_and_masking():
    for size in (5, 300, 70000):
        payload = bytes(range(256)) * (size // 256) + b"x" * (size % 256)
        frame = encode_frame(payload, mask_key=b"\x01\x02\x03\x04")
        assert frame[1] & 0x80  # client frames are masked
        op, data, used = decode_frame(frame)
        assert op == 1 and data == payload and used == len(frame)
        assert decode_frame(frame[:-1]) is None
    # unmasked server frame
    assert decode_frame(b"\x81\x02hi") == (1, b"hi", 4)


def test_ws_accept_key_matches_rfc_example():
    assert accept_key("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="


def test_remote_only_private_hosts():
    _check_host("192.168.1.50")
    for bad in ("8.8.8.8", "127.0.0.1"):
        with pytest.raises(RemoteError):
            _check_host(bad)


def test_cli_press_rejects_unsafe_key():
    from qn85ctl.cli import build_parser

    with pytest.raises(SystemExit):
        build_parser().parse_args(["remote", "press", "KEY_POWER"])


def test_remote_token_is_secret_in_config_show(capsys):
    from qn85ctl.cli import main
    from qn85ctl.core.config import Config

    cfg = Config.load()
    cfg.remote_token = "12345678"
    cfg.save()
    assert main(["config", "show", "--json"]) == 0
    assert main(["config", "show"]) == 0
    out = capsys.readouterr().out
    assert "12345678" not in out and "paired" in out


# --------------------------------------------------------------------------- resilience (real-TV regressions)
def test_malformed_http_status_from_tv_is_unknown_not_crash():
    """The QN85B answered 'HTTP/1.1 65535' mid-run; that raised BadStatusLine and aborted the suite."""
    import http.client

    def bad(url, timeout):
        raise http.client.BadStatusLine("HTTP/1.1 65535")

    assert fetch_app_status("192.168.1.50", "111299001912", opener=bad) is None
    from qn85ctl.discovery.rest import fetch_device_info

    assert fetch_device_info("192.168.1.50", opener=bad) is None


class FlakyTv(FakeTv):
    def __init__(self, *a, unanswered=(), explode_on=(), **kw):
        super().__init__(*a, **kw)
        self.unanswered, self.explode_on = set(unanswered), set(explode_on)

    def status(self, sid):
        return None if sid in self.unanswered else super().status(sid)

    def launch(self, tid):
        if tid in self.explode_on:
            raise RuntimeError("boom")
        return super().launch(tid)


def test_step_errors_and_unanswered_status_do_not_abort_or_blame_app():
    clock = Clock()
    tgts = T + [Target("MEGOGO", "mg", "mg")]
    tv = FlakyTv(clock, ["yt", "nf", "mg"], unanswered=("nf",), explode_on=("mg",))
    res = run_suite(tv, clock, tgts, SuiteConfig("t", 1, 1, 1, launch_timeout_s=5))
    by = {s.app: s for s in res.samples if s.scenario == "launch"}
    assert by["YouTube"].ok  # run continued past the bad steps
    assert "never reported" in by["Netflix"].note
    assert by["MEGOGO"].note.startswith("step error: RuntimeError")
    v = build_verdict(res)
    assert not any(f.severity == "critical" for f in v.findings)
    assert sum("couldn't be confirmed" in f.title for f in v.findings) == 2


# --------------------------------------------------------------------------- teardown
def test_teardown_restores_initial_state_closing_only_test_started_apps():
    clock = Clock()
    tv = FakeTv(clock, ["yt", "nf", "mg"], running=("yt", "mg"))
    res = Runner(tv, SuiteConfig("t", 1, 1, 2, pace_s=0.5), log=lambda m: None, clock=clock,
                 sleep=clock.sleep).run(T, extra_watch=[Target("MEGOGO", "mg", "mg")])
    assert res.teardown.startswith("returned to Home (verified")
    assert res.started_by_test == ["Netflix"] and res.closed_by_teardown == ["Netflix"]
    assert tv.closed == ["nf"]  # YouTube and MEGOGO were already running: never closed
    assert {a for a, st in tv.apps.items() if st["running"]} == {"yt", "mg"}  # same as before the test
    assert not any(tv._visible(a) for a in tv.apps) and res.restored


def test_teardown_brings_back_the_app_that_was_on_screen():
    clock = Clock()
    tv = FakeTv(clock, ["yt", "nf"], running=("yt",))
    tv.apps["yt"]["visible_at"] = 0.0  # user was watching YouTube
    clock.t = 1.0
    res = run_suite(tv, clock, T)
    assert res.foreground_before == "YouTube"
    assert tv._visible("yt") and not tv.apps["nf"]["running"]
    assert res.restored and "YouTube back on screen" in res.teardown


class NoCloseTv(FakeTv):
    def close(self, sid):
        return False


def test_teardown_reports_apps_it_could_not_close():
    clock = Clock()
    res = run_suite(NoCloseTv(clock, ["yt", "nf"]), clock, T)
    assert sorted(res.left_running) == ["Netflix", "YouTube"] and not res.restored
    assert any("not fully restored" in f.title for f in build_verdict(res).findings)


def test_close_app_rest_call():
    from qn85ctl.discovery.rest import close_app

    seen = {}

    def opener(req, timeout):
        seen["method"], seen["url"] = req.get_method(), req.full_url
        return _Resp(b"true")

    assert close_app("192.168.1.50", "3201505002589", opener=opener)
    assert seen == {"method": "DELETE", "url": "http://192.168.1.50:8001/api/v2/applications/3201505002589"}
    assert not close_app("192.168.1.50", "x", opener=lambda r, timeout: _Resp(b"false"))
    with pytest.raises(ValueError):
        close_app("192.168.1.50", "a/b")


class StuckTv(FakeTv):
    def press(self, key):
        self.keys.append(key)  # Home has no effect


def test_teardown_reports_when_home_does_not_take_effect():
    clock = Clock()
    tv = StuckTv(clock, ["yt", "nf"], running=("yt", "nf"))  # already running: teardown must not close them
    cfg = SuiteConfig("t", 1, 1, 1, pace_s=0.2, home_timeout_s=1)
    res = run_suite(tv, clock, T, cfg)
    assert res.teardown.startswith("Home pressed twice but still on screen: Netflix") and not res.restored
    assert any("not fully restored" in f.title for f in build_verdict(res).findings)


def test_teardown_runs_after_ctrl_c():
    clock = Clock()

    class InterruptTv(FakeTv):
        def launch(self, tid):
            if tid == "nf":
                raise KeyboardInterrupt
            return super().launch(tid)

    tv = InterruptTv(clock, ["yt", "nf"])
    res = run_suite(tv, clock, T)
    assert res.aborted == "interrupted by user"
    assert res.teardown.startswith("returned to Home")


class HomeIgnoredTv(FakeTv):
    """Like Browser/Apple TV on the QN85B: Home doesn't change what the TV reports for some apps."""

    def __init__(self, *a, sticky=(), **kw):
        super().__init__(*a, **kw)
        self.sticky = set(sticky)

    def press(self, key):
        self.keys.append(key)
        now = self.clock() * 1000
        for a, st in self.apps.items():
            if key == "KEY_HOME" and self._visible(a) and a not in self.sticky:
                st["hidden_at"] = now + self.home_ms


def test_restored_judged_by_end_state_matching_start_state():
    clock = Clock()
    tv = HomeIgnoredTv(clock, ["yt", "nf"], running=("yt", "nf"), sticky=("nf",))
    tv.apps["nf"]["visible_at"] = 0.0  # user had Netflix on screen
    clock.t = 1.0
    res = run_suite(tv, clock, T)
    assert res.foreground_before == "Netflix" and tv._visible("nf")
    assert res.restored  # Home didn't work for Netflix, but the TV ended exactly as it started


def test_app_reported_visible_behind_home_is_learned_not_a_failure():
    """QN85B, confirmed by eye: Home works, but Browser/Apple TV keep reporting visible=true behind Home."""
    from qn85ctl.e2e.engine import BEHIND_HOME

    clock = Clock()
    tv = HomeIgnoredTv(clock, ["yt", "nf"], running=("yt", "nf"), sticky=("nf",))
    res = run_suite(tv, clock, T)
    assert res.home_sticky == ["nf"]
    nf_home = [s for s in res.samples if s.scenario == "return_home" and s.app == "Netflix"]
    assert nf_home and all(s.note == BEHIND_HOME for s in nf_home)
    assert res.restored and "behind the Home screen" in res.teardown
    v = build_verdict(res)
    assert not any("didn't always take effect" in f.title for f in v.findings)
    assert any("not measurable" in f.title for f in v.findings)


def test_known_behind_home_app_is_not_treated_as_on_screen_at_start():
    """Run #2 regression: the TV was on Home, Browser reported visible, and teardown reopened Browser."""
    clock = Clock()
    tv = HomeIgnoredTv(clock, ["yt", "nf"], running=("yt", "nf"), sticky=("nf",))
    tv.apps["nf"]["visible_at"] = 0.0  # stale "visible" while Home is on screen
    clock.t = 1.0
    res = Runner(tv, SuiteConfig("t", 1, 1, 1, pace_s=0.5), log=lambda m: None, clock=clock, sleep=clock.sleep,
                 known_sticky={"nf"}).run(T)
    assert res.foreground_before is None and "treated as Home" in res.start_note
    assert "back on screen" not in res.teardown  # Netflix not reopened by teardown
