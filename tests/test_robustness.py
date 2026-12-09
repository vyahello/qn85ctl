import io
import json
import os
import sqlite3
import subprocess
import time

import pytest

from qn85ctl.cli import build_parser, main
from qn85ctl.core.config import Config
from qn85ctl.core.db import SCHEMA_VERSION, Store
from qn85ctl.core.device import DeviceContext
from qn85ctl.core.hostcheck import macos_firewall_status, parse_listapps
from qn85ctl.core.safety import redact
from qn85ctl.discovery.rest import fetch_device_info, parse_device_info

TV = "192.168.1.103:26101"


# --- retries --------------------------------------------------------------
def test_read_only_retried_once_on_transient(make_client):
    c, runner = make_client()
    seq = iter([("", "error: protocol fault (no status)", 1), ("intershell_support:disabled\n", "", 0)])
    runner.responses = {}
    runner.default = None

    def responder(argv, **kw):
        runner.calls.append(argv)
        out, err, rc = next(seq)
        return subprocess.CompletedProcess(argv, rc, out, err)

    c._runner = responder
    assert c.run_checked("capability").ok
    assert len(runner.calls) == 2 and c.retries == 1


def test_mutating_never_retried(make_client):
    c, runner = make_client({("shell", "0", "was_execute", "BEd6UQZYva.mggtizen"): subprocess.TimeoutExpired(["sdb"], 1)})
    r = c.run("was_execute", "BEd6UQZYva.mggtizen")
    assert r.timed_out and len(runner.calls) == 1 and c.retries == 0


def test_permanent_failure_not_retried(make_client):
    c, runner = make_client({("pull",): ("", "", 0)}, default=("", "error: You cannot pull files from this path", 1))
    c.run("probe_pull_meminfo", "/tmp/x")
    assert len(runner.calls) == 1


# --- device context / reconnect -------------------------------------------
def _ctx(responses):
    from qn85ctl.core.sdb_client import SdbClient
    from tests.conftest import FakeRunner

    runner = FakeRunner(responses)
    client = SdbClient("/usr/bin/sdb", runner=runner, sleep=lambda _s: None)
    cfg = Config(selected_serial=TV, last_known_host="192.168.1.103")
    ctx = DeviceContext(cfg, client, Store(":memory:"))
    ctx._rest_loaded = True  # no network in tests
    return ctx, runner


def test_reconnects_once_when_tv_dropped():
    ctx, runner = _ctx({("devices",): ("List of devices attached\n", "", 0),
                        ("connect", TV): ("connecting to 192.168.1.103:26101 ...\nconnected to 192.168.1.103:26101\n", "", 0)})
    calls = {"n": 0}
    orig = runner.__call__

    def devices_after_connect(argv, **kw):
        if argv[1:] == ["devices"]:
            calls["n"] += 1
            if calls["n"] > 1:
                return subprocess.CompletedProcess(argv, 0, f"List of devices attached\n{TV}\tdevice\tQE55QN85BAUXUA\n", "")
        return orig(argv, **kw)

    ctx.client._runner = devices_after_connect
    dev = ctx.attach(interactive=False)
    assert dev.serial == TV and ctx.reconnected


def test_no_reconnect_when_present():
    ctx, runner = _ctx({("devices",): (f"List of devices attached\n{TV}\tdevice\tQE55QN85BAUXUA\n", "", 0)})
    ctx.attach(interactive=False)
    assert not ctx.reconnected and all("connect" not in c for c in runner.calls)


def test_model_and_firmware_provenance():
    ctx, _ = _ctx({("devices",): (f"List of devices attached\n{TV}\tdevice\tQE55QN85BAUXUA\n", "", 0)})
    ctx.attach(interactive=False)
    assert ctx.model().value == "QE55QN85BAUXUA" and str(ctx.model().provenance) == "measured:sdb"
    assert ctx.firmware().value is None and str(ctx.firmware().provenance) == "unavailable"
    ctx.config.recorded["firmware"] = "T-PTMDEUC-1722.1"
    assert str(ctx.firmware().provenance) == "recorded"


# --- config -----------------------------------------------------------------
def test_corrupt_config_is_backed_up(isolated_home):
    Config.path().write_text("{not json")
    cfg = Config.load()
    assert cfg.selected_serial is None
    assert list(Config.path().parent.glob("config.corrupt-*.json"))


def test_config_roundtrip_and_unknown_keys(isolated_home):
    Config.path().write_text(json.dumps({"selected_serial": TV, "future_key": 1, "protected_apps": "oops"}))
    cfg = Config.load()
    assert cfg.selected_serial == TV and cfg.protected_apps == []
    cfg.protected_apps = ["Netflix"]
    cfg.save()
    assert Config.load().protected_apps == ["Netflix"]
    assert oct(Config.path().stat().st_mode & 0o777) == "0o600"


def test_config_cli_commands(isolated_home, capsys):
    assert main(["config", "set", "firmware", "T-PTMDEUC-1722.1"]) == 0
    assert main(["config", "protect", "Netflix", "MEGOGO"]) == 0
    assert main(["config", "unprotect", "Netflix"]) == 0
    cfg = Config.load()
    assert cfg.recorded["firmware"] == "T-PTMDEUC-1722.1" and cfg.protected_apps == ["MEGOGO"]
    assert main(["config", "unset", "firmware"]) == 0
    assert "firmware" not in Config.load().recorded


# --- REST endpoint ------------------------------------------------------------
REST = {"device": {"modelName": "QE55QN85BAUXUA", "model": "22_PONTUSM_QTV", "PowerState": "on",
                   "firmwareVersion": "Unknown", "networkType": "wired", "duid": "uuid:SECRETDUID-1234",
                   "wifiMac": "aa:bb:cc:dd:ee:ff", "id": "uuid:ABCDEF-123456", "ip": "192.168.1.103"},
        "version": "2.0.25"}


def test_rest_keeps_only_safe_fields_and_redacts_ids():
    fields, version = parse_device_info(REST)
    assert fields["PowerState"] == "on" and version == "2.0.25"
    assert not {"duid", "wifiMac", "id", "ip"} & set(fields)
    assert "SECRETDUID" not in redact("x uuid:SECRETDUID-1234 y")
    assert redact("tv at 192.168.1.103") == "tv at 192.168.1.103"  # IPs stay readable


def test_rest_fetch_handles_errors():
    class Resp(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    info = fetch_device_info("192.168.1.103", opener=lambda url, timeout: Resp(json.dumps(REST).encode()))
    assert info.power_state == "on" and info.firmware is None

    def boom(url, timeout):
        raise OSError("unreachable")

    assert fetch_device_info("192.168.1.103", opener=boom) is None
    assert fetch_device_info("192.168.1.103", opener=lambda u, timeout: Resp(b"<html>")) is None
    with pytest.raises(ValueError):
        fetch_device_info("tv.local; rm -rf /")


# --- host checks ------------------------------------------------------------
LISTAPPS = """ALF: total number of apps = 3

1 : /Applications/Foo.app
 \t (Allow incoming connections)

2 : /opt/py/Python.app
 \t (Block incoming connections)

3 : org.python.python
 \t (Allow incoming connections)
"""


def test_parse_listapps():
    assert parse_listapps(LISTAPPS) == {"/Applications/Foo.app": "allow", "/opt/py/Python.app": "block",
                                        "org.python.python": "allow"}


@pytest.mark.parametrize("global_state,app,expected", [
    ("Firewall is disabled. (State = 0)", "/x/Python.app", "off"),
    ("Firewall is enabled. (State = 1)", "/Applications/Foo.app", "allowed"),
    ("Firewall is enabled. (State = 1)", "/opt/py/Python.app", "blocked"),
    ("Firewall is enabled. (State = 1)", "/new/Python.app", "no-rule"),
])
def test_firewall_status(monkeypatch, global_state, app, expected):
    from pathlib import Path

    monkeypatch.setattr("platform.system", lambda: "Darwin")

    def runner(args):
        return global_state if args[-1] == "--getglobalstate" else LISTAPPS

    assert macos_firewall_status(Path(app), runner=runner).state == expected


# --- database --------------------------------------------------------------------
def test_db_schema_version_and_wal(tmp_path):
    db = tmp_path / "x.db"
    Store(db).close()
    conn = sqlite3.connect(db)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()


def test_db_from_newer_version_refused(tmp_path):
    db = tmp_path / "x.db"
    Store(db).close()
    conn = sqlite3.connect(db)
    conn.execute(f"PRAGMA user_version={SCHEMA_VERSION + 5}")
    conn.commit()
    conn.close()
    with pytest.raises(RuntimeError, match="newer"):
        Store(db)


def test_legacy_unversioned_db_upgrades(tmp_path):
    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE measurements (id INTEGER PRIMARY KEY, ts TEXT NOT NULL, serial TEXT, metric TEXT NOT NULL,"
                 " value REAL, unit TEXT, provenance TEXT NOT NULL, source TEXT, note TEXT)")
    conn.execute("INSERT INTO measurements (ts, metric, value, provenance) VALUES ('2026-01-01', 'm', 1, 'manual')")
    conn.commit()
    conn.close()
    with Store(db) as s:
        assert s.measurements("m")[0]["value"] == 1  # data kept, other tables created


# --- transcripts ------------------------------------------------------------------
def test_transcript_rotation(isolated_home, make_client):
    from qn85ctl.core import config as cfgmod

    old = cfgmod.transcripts_dir() / "sdb-20200101.log"
    old.write_text("x")
    past = time.time() - 30 * 86400
    os.utime(old, (past, past))
    make_client()  # client creation rotates
    assert not old.exists()


# --- CLI ------------------------------------------------------------------------------
def test_every_subcommand_has_help(capsys):
    parser = build_parser()

    def walk(p, path):
        for a in p._actions:
            if hasattr(a, "choices") and isinstance(a.choices, dict):
                for name, sp in a.choices.items():
                    with pytest.raises(SystemExit) as e:
                        sp.parse_args(["--help"])
                    assert e.value.code == 0, path + [name]
                    walk(sp, path + [name])

    walk(parser, [])


def test_unexpected_errors_are_friendly(monkeypatch, capsys):
    import qn85ctl.cli as cli

    def boom(a):
        raise ZeroDivisionError("kaboom")

    monkeypatch.setattr(cli, "cmd_bench_list", boom)
    assert main(["bench", "list"]) == 1
    assert "Unexpected error" in capsys.readouterr().out
    with pytest.raises(ZeroDivisionError):
        main(["--debug", "bench", "list"])


def test_companion_export(tmp_path):
    dest = tmp_path / "tm"
    assert main(["companion", "export", str(dest)]) == 0
    assert (dest / "config.xml").exists() and (dest / "app.js").exists()
    assert main(["companion", "export", str(dest)]) == 1  # refuses non-empty target


def test_root_assessment_is_model_aware():
    from qn85ctl.security.root_assessment import assess, firmware_build, model_family

    caps = {"sdbd_rootperm": "disabled", "rootonoff_support": "disabled", "intershell_support": "disabled",
            "appcmd_support": "disabled"}
    assert model_family("QE55QN85BAUXUA") == "QN85B" and model_family("UE43BU8075UXXU") == "BU8075U"
    assert firmware_build("T-PTMDEUC-1722.1") == "1722.1"
    exact = assess(caps, "T-PTMDEUC-1722.1", "QE55QN85BAUXUA")
    assert "QN85B on firmware 1722.1" in exact["verdict"]
    assert any(e["applies_to_this_tv"].startswith("MATCHES") for e in exact["evidence"])
    other = assess(caps, "T-XXXX-1722.0", "QE65QN90BATXXU")
    assert "firmware branch" in other["verdict"]
    unknown = assess(caps, None, "QE55QN85BAUXUA")
    assert "Firmware unknown" in unknown["verdict"]


def test_no_route_to_host_gives_local_network_hint(monkeypatch, capsys):
    import errno

    from qn85ctl import cli

    def boom(a):
        raise OSError(errno.EHOSTUNREACH, "No route to host")

    monkeypatch.setattr(cli, "cmd_remote_unpair", boom)
    assert cli.main(["remote", "unpair"]) == 2
    assert "Local Network" in capsys.readouterr().out


def test_other_oserrors_stay_generic(monkeypatch, capsys):
    import errno

    from qn85ctl import cli

    def boom(a):
        raise OSError(errno.ECONNREFUSED, "Connection refused")

    monkeypatch.setattr(cli, "cmd_remote_unpair", boom)
    assert cli.main(["remote", "unpair"]) == 1
    assert "Unexpected error" in capsys.readouterr().out
