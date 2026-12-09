import subprocess

import pytest

from qn85ctl.core.exceptions import DeviceNotFoundError, OperationNotAllowedError, SdbCommandError
from qn85ctl.core.models import CommandResult, ProbeStatus
from qn85ctl.core.sdb_client import OPERATIONS, Verification, classify


def test_build_args_uses_serial_and_template(make_client):
    c, _ = make_client()
    assert c.build_args("vd_applist") == ["/usr/bin/sdb", "-s", "192.168.1.103:26101", "shell", "0", "vd_applist"]
    assert c.build_args("was_execute", "BEd6UQZYva.mggtizen")[-1] == "BEd6UQZYva.mggtizen"


def test_unknown_operation_rejected(make_client):
    c, _ = make_client()
    with pytest.raises(OperationNotAllowedError):
        c.build_args("rm_rf")


@pytest.mark.parametrize("bad", ["a; reboot", "x && rm -rf /", "$(id)", "a b", "", "../etc", "`id`", "-rf"])
def test_injection_in_app_id_rejected(make_client, bad):
    c, _ = make_client()
    with pytest.raises(OperationNotAllowedError):
        c.build_args("was_execute", bad)


def test_argument_required_and_forbidden(make_client):
    c, _ = make_client()
    with pytest.raises(OperationNotAllowedError):
        c.build_args("was_execute")
    with pytest.raises(OperationNotAllowedError):
        c.build_args("vd_applist", "extra")


def test_connect_refuses_mac_server_port(make_client):
    c, _ = make_client()
    with pytest.raises(OperationNotAllowedError):
        c.build_args("connect", "192.168.1.103:26099")
    assert c.build_args("connect", "192.168.1.103:26101")[-1] == "192.168.1.103:26101"


def test_no_serial_raises(make_client):
    c, _ = make_client(serial=None)
    with pytest.raises(DeviceNotFoundError):
        c.build_args("capability")


def test_unverified_operations_refused(make_client):
    c, runner = make_client()
    for key in ("kill", "vd_appuninstall"):
        assert OPERATIONS[key].verification is Verification.UNVERIFIED
        with pytest.raises(OperationNotAllowedError):
            c.run(key, "BEd6UQZYva")
    assert runner.calls == []


def test_every_mutating_op_is_known():
    mutating = {k for k, op in OPERATIONS.items() if op.mutating}
    assert mutating == {"was_execute", "kill", "vd_appuninstall"}


def test_empty_stdout_is_not_success(make_client):
    c, _ = make_client({("shell", "uptime"): ("", "", 0)})
    r = c.run("probe_shell_uptime")
    assert r.returncode == 0 and not r.ok
    assert classify(r) is ProbeStatus.EMPTY_RESULT


def test_run_checked_raises_on_empty(make_client):
    c, _ = make_client({("shell", "0", "applist"): ("", "", 0)})
    with pytest.raises(SdbCommandError, match="no output"):
        c.run_checked("applist")


def test_timeout_classified(make_client):
    c, _ = make_client({("capability",): subprocess.TimeoutExpired(["sdb"], 1)})
    r = c.run("capability")
    assert r.timed_out and classify(r) is ProbeStatus.TIMEOUT
    with pytest.raises(SdbCommandError, match="timed out"):
        c.run_checked("capability")


def test_disconnect_detected(make_client):
    c, _ = make_client({("capability",): ("", "error: device not found", 1)})
    with pytest.raises(DeviceNotFoundError):
        c.run_checked("capability")


def test_server_restart_detected(make_client):
    c, _ = make_client({("devices",): ("* daemon not running. starting it now on port 26099 *\n* daemon started successfully *\nList of devices attached\n", "", 0)})
    assert c.run("devices").server_restarted


@pytest.mark.parametrize("stdout,stderr,rc,expected", [
    ("device\n", "", 0, ProbeStatus.SUPPORTED),
    ("", "", 0, ProbeStatus.EMPTY_RESULT),
    ("", "error: You cannot pull files from this path", 1, ProbeStatus.PERMISSION_DENIED),
    ("", "closed", 1, ProbeStatus.UNSUPPORTED),
    ("", "weird", 7, ProbeStatus.UNKNOWN),
    ("", "error: device offline", 1, ProbeStatus.UNKNOWN),
])
def test_classify(stdout, stderr, rc, expected):
    assert classify(CommandResult(["sdb"], rc, stdout, stderr, 1.0)) is expected


def test_duid_registered_and_redacted_in_transcript(make_client, isolated_home):
    c, _ = make_client({("shell", "0", "getduid"): ("ABCDEFG1234567\n", "", 0)})
    c.run("getduid")
    from qn85ctl.core.safety import redact

    assert redact("my duid ABCDEFG1234567") == "my duid [REDACTED]"
    logs = list((isolated_home / "home" / "transcripts").glob("*.log"))
    assert logs and "ABCDEFG1234567" not in logs[0].read_text()


def test_probe_cache_skips_known_silent_commands(make_client, tmp_path):
    from qn85ctl.core.db import Store
    from qn85ctl.discovery.probe import PROBE_KEYS, run_probes

    c, runner = make_client(default=("", "", 0))
    store = Store(tmp_path / "p.db")
    run_probes(c, store, c.serial)
    first = len(runner.calls)
    assert first == len(PROBE_KEYS)
    res = run_probes(c, store, c.serial)
    assert len(runner.calls) == first  # all EMPTY_RESULT → cached, not re-run
    assert all(p.cached for p in res)
    run_probes(c, store, c.serial, recheck=True)
    assert len(runner.calls) == 2 * first
