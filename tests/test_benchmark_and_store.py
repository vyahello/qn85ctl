from types import SimpleNamespace

import pytest

from qn85ctl.benchmarking.launch_timer import compare, manual_stopwatch, resolve_scenario, summarize, timed_launch
from qn85ctl.core.db import Store
from qn85ctl.core.models import Provenance
from qn85ctl.diagnostics import collectors
from qn85ctl.reporting import report as rp


def clock_from(values):
    it = iter(values)
    return lambda: next(it)


def test_timed_launch_separates_dispatch_and_visual():
    outcome = SimpleNamespace(accepted=True, dispatch_ms=40.0, wascmd_ms=34)
    t = timed_launch(lambda: outcome, "ready?", measure_responsive=True,
                     input_fn=lambda _: "", clock=clock_from([100.0, 102.5, 103.0]))
    assert t.dispatch_ms == 40.0 and t.wascmd_ms == 34
    assert t.visual_ready_ms == pytest.approx(2500.0)
    assert t.responsive_ms == pytest.approx(3000.0)
    assert t.visual_ready_ms != t.dispatch_ms


def test_timed_launch_not_acknowledged():
    t = timed_launch(lambda: SimpleNamespace(accepted=False, dispatch_ms=10.0, wascmd_ms=None), "x",
                     measure_responsive=False, input_fn=lambda _: "", clock=clock_from([0.0]))
    assert not t.ok and t.visual_ready_ms is None


def test_manual_stopwatch():
    scn = resolve_scenario("hdmi-switch", input_name="PS5")
    assert scn.key == "hdmi:ps5" and "PS5" in scn.ready_prompt
    t = manual_stopwatch(scn, input_fn=lambda _: "", clock=clock_from([10.0, 11.25]))
    assert t.visual_ready_ms == pytest.approx(1250.0) and t.dispatch_ms is None


def test_summarize_and_compare():
    b = summarize([3000, 3100, 2900, None])
    lat = summarize([2000, 2100, 1900])
    assert b.n == 3 and b.median == 3000
    c = compare(b, lat)
    assert c["delta_ms"] == -1000 and c["delta_pct"] == pytest.approx(-33.3, abs=0.1)
    assert c["significant"] is True
    assert compare(summarize([3000]), summarize([2900]))["significant"] is False  # n<3
    assert summarize([]) is None and compare(None, lat) is None


def test_store_roundtrip_and_comparison(tmp_path):
    s = Store(tmp_path / "t.db")
    for label, vals in (("baseline", [3000, 3100, 2900]), ("after-ads-off", [2500, 2600, 2400])):
        for i, v in enumerate(vals, 1):
            s.add_benchmark(serial="x", scenario="megogo", app_id="BEd6UQZYva.mggtizen", label=label, run_index=i,
                            dispatch_ms=40.0, wascmd_ms=30, visual_ready_ms=v, responsive_ms=None,
                            mem_avail_before=None, mem_avail_after=None, cpu_before=None, cpu_after=None, ok=1, notes="")
    assert s.benchmark_labels() == ["baseline", "after-ads-off"]
    cmp_ = rp.benchmark_comparison(s, "baseline", "latest")
    vis = cmp_["scenarios"]["megogo"]["visual_ready_ms"]["comparison"]
    assert cmp_["latest"] == "after-ads-off" and vis["delta_ms"] == -500


def test_inventory_snapshot_redacts(tmp_path):
    from qn85ctl.core.safety import register_secret

    register_secret("SECRETDUID99")
    s = Store(tmp_path / "t.db")
    s.add_inventory_snapshot("x", "user_apps", [{"app_id": "a", "note": "SECRETDUID99"}])
    assert "SECRETDUID99" not in s.inventory_snapshots("user_apps")[0]["data_json"]


def test_diagnostics_never_fabricate_without_data(tmp_path):
    s = Store(tmp_path / "t.db")
    items = collectors.memory(s) + collectors.cpu(s, {"cpu_arch": "armv7", "architecture": "32"})
    by = {i.metric: i.value for i in items}
    for m in ("total_ram", "available_ram", "used_ram", "cpu_load", "per_process_memory", "temperature"):
        assert by[m].value is None and by[m].provenance is Provenance.UNAVAILABLE
    assert by["architecture"].provenance is Provenance.MEASURED_SDB


def test_diagnostics_use_companion_and_manual_data(tmp_path):
    from qn85ctl.core.db import now_iso

    s = Store(tmp_path / "t.db")
    ts = now_iso()
    s.add_measurement("mem_total_bytes", 2.5 * 2**30, "B", Provenance.MEASURED_TIZEN_API, ts=ts)
    s.add_measurement("mem_available_bytes", 1.0 * 2**30, "B", Provenance.MEASURED_TIZEN_API, ts=ts)
    s.add_measurement("devicecare_ram_used_pct", 61, "%", Provenance.MANUAL)
    by = {i.metric: i.value for i in collectors.memory(s)}
    assert by["used_ram"].value == pytest.approx(1536.0) and by["used_ram"].provenance is Provenance.MEASURED_TIZEN_API
    assert by["devicecare_ram_used"].provenance is Provenance.MANUAL


def test_markdown_report_has_provenance(tmp_path):
    rep = rp.build({"diagnostics": [{"group": "memory", "metric": "available_ram", "value": None,
                                     "provenance": "unavailable", "note": "x", "unit": "MiB"}],
                    "limitations": rp.LIMITATIONS})
    md = rp.to_markdown(rep)
    assert "`[unavailable]`" in md and "## Limitations" in md
    p = rp.write(rep, "json", tmp_path)
    assert p.exists() and p.suffix == ".json"


def test_scenarios_require_their_parameters():
    with pytest.raises(ValueError):
        resolve_scenario("hdmi-switch")
    with pytest.raises(ValueError):
        resolve_scenario("app")
    assert resolve_scenario("app", app_name="MEGOGO: ТБ").key == "app:megogo-тб"
