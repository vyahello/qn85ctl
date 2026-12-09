import subprocess
from pathlib import Path

import pytest

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("QN85CTL_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("QN85CTL_REPORTS", str(tmp_path / "reports"))
    from qn85ctl.core.safety import clear_secrets

    clear_secrets()
    yield tmp_path


@pytest.fixture
def fixture_text():
    return lambda name: (FIX / name).read_text(encoding="utf-8")


class FakeRunner:
    """Maps the argv tail (after sdb [-s serial]) to canned outputs."""

    def __init__(self, responses=None, default=("", "", 0)):
        self.responses = responses or {}
        self.default = default
        self.calls = []

    def __call__(self, argv, **kw):
        assert kw.get("shell") is False, "shell=True is forbidden"
        assert kw.get("stdin") is subprocess.DEVNULL, "sdb must never inherit the terminal's stdin"
        assert isinstance(argv, list)
        self.calls.append(argv)
        tail = argv[3:] if len(argv) > 2 and argv[1] == "-s" else argv[1:]
        resp = self.responses.get(tuple(tail), self.default)
        if isinstance(resp, Exception):
            raise resp
        out, err, rc = resp
        return subprocess.CompletedProcess(argv, rc, out, err)


@pytest.fixture
def fake_runner():
    return FakeRunner


@pytest.fixture
def make_client():
    from qn85ctl.core.sdb_client import SdbClient

    def _make(responses=None, serial="192.168.1.103:26101", **kw):
        runner = FakeRunner(responses, **kw)
        return SdbClient("/usr/bin/sdb", serial, runner=runner, sleep=lambda _s: None), runner

    return _make
