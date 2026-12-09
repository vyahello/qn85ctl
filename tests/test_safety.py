import pytest

from qn85ctl.cli import build_parser
from qn85ctl.core.exceptions import DeviceNotFoundError, DeviceSelectionError, Qn85Error, SafetyAbortError
from qn85ctl.core.models import AttachedDevice
from qn85ctl.core.safety import DestructivePlan, confirm_destructive, redact, register_secret, reject_bulk
from qn85ctl.discovery.devices import normalize_target, select_device

PLAN = DestructivePlan("Uninstall", ["sdb", "shell", "0", "vd_appuninstall", "g0l3ad0res"], "e-Manual",
                       "removed", "reinstall", "g0l3ad0res")


def test_confirmation_requires_exact_token():
    out = []
    confirm_destructive(PLAN, input_fn=lambda _: "g0l3ad0res", print_fn=out.append)
    assert any("vd_appuninstall g0l3ad0res" in line for line in out)  # exact command shown


@pytest.mark.parametrize("typed", ["y", "yes", "G0L3AD0RES", "g0l3ad0re", ""])
def test_confirmation_rejects_anything_else(typed):
    with pytest.raises(SafetyAbortError):
        confirm_destructive(PLAN, input_fn=lambda _: typed, print_fn=lambda _: None)


def test_confirmation_eof_aborts():
    def eof(_):
        raise EOFError

    with pytest.raises(SafetyAbortError):
        confirm_destructive(PLAN, input_fn=eof, print_fn=lambda _: None)


def test_bulk_rejected():
    with pytest.raises(SafetyAbortError):
        reject_bulk(["a", "b"])
    reject_bulk(["a"])


def test_no_force_flags_anywhere():
    parser = build_parser()

    def walk(p):
        for a in p._actions:
            for opt in a.option_strings:
                assert opt not in {"--force", "-f", "--yes", "-y", "--no-confirm"}, opt
            if hasattr(a, "choices") and isinstance(a.choices, dict):
                for sp in a.choices.values():
                    walk(sp)

    walk(parser)


def test_duid_redaction():
    register_secret("4CCXXXYYYZZZ1")
    assert "4CCXXXYYYZZZ1" not in redact("id=4CCXXXYYYZZZ1 duid: 4CCXXXYYYZZZ1")
    assert redact('{"duid": "QWERTY123456"}') == '{"duid": "[REDACTED]"}'
    assert redact("DUID=ABCDEF123456") == "DUID=[REDACTED]"
    assert redact("nothing secret") == "nothing secret"


def test_normalize_target_and_port_guard():
    assert normalize_target("192.168.1.100") == "192.168.1.100:26101"
    assert normalize_target("192.168.1.103:26101") == "192.168.1.103:26101"
    with pytest.raises(Qn85Error, match="26099"):
        normalize_target("192.168.1.103:26099")
    with pytest.raises(ValueError):
        normalize_target("tv; rm -rf /")


def _d(serial, state="device"):
    return AttachedDevice(serial, state, "QE55QN85BAUXUA")


def test_select_single_device():
    assert select_device([_d("192.168.1.103:26101")], None, interactive=False).serial == "192.168.1.103:26101"


def test_select_preferred_among_many():
    devs = [_d("192.168.1.100:26101"), _d("192.168.1.103:26101")]
    assert select_device(devs, "192.168.1.103:26101", interactive=False).serial == "192.168.1.103:26101"


def test_select_many_noninteractive_raises():
    with pytest.raises(DeviceSelectionError):
        select_device([_d("192.168.1.100:26101"), _d("192.168.1.103:26101")], None, interactive=False)


def test_select_many_interactive():
    devs = [_d("192.168.1.100:26101"), _d("192.168.1.103:26101")]
    assert select_device(devs, None, interactive=True, input_fn=lambda _: "2", print_fn=lambda _: None).serial.endswith(".103:26101")


def test_dhcp_change_falls_back_to_only_device():
    # Persisted .100 vanished; TV now at .103 → selected automatically.
    assert select_device([_d("192.168.1.103:26101")], "192.168.1.100:26101", interactive=False).serial.endswith(".103:26101")


def test_offline_devices_ignored():
    with pytest.raises(DeviceNotFoundError):
        select_device([_d("192.168.1.103:26101", "offline")], None, interactive=False)


def test_reconnect_after_disconnect(make_client):
    from qn85ctl.core.exceptions import DeviceNotFoundError as DNF

    c, runner = make_client({("capability",): ("", "error: device not found", 1)})
    with pytest.raises(DNF):
        c.run_checked("capability")
    runner.responses[("capability",)] = ("intershell_support:disabled\n", "", 0)
    assert c.run_checked("capability").ok
