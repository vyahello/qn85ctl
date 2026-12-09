"""Read-only checks of the computer running qn85ctl (Python version, macOS firewall).

The macOS Application Firewall silently drops incoming connections to apps that
have no rule (the server sees "Socket is not connected"). `socketfilterfw
--getappblocked` is unreliable — it reports "permitted" even for apps that
don't exist — so the rule list (`--listapps`) is parsed instead. No sudo is
needed for any of these queries, and nothing is changed.
"""

from __future__ import annotations

import platform
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

MIN_PYTHON = (3, 12)
SOCKETFILTERFW = "/usr/libexec/ApplicationFirewall/socketfilterfw"


@dataclass(slots=True)
class FirewallStatus:
    state: str  # off | allowed | blocked | no-rule | unknown | not-macos
    app_path: str | None
    detail: str

    @property
    def ok(self) -> bool:
        return self.state in {"off", "allowed", "not-macos"}


def python_app_path() -> Path:
    """The executable the macOS firewall sees for this interpreter."""
    framework_app = Path(sys.base_prefix) / "Resources" / "Python.app"
    if framework_app.exists():  # python.org / pyenv framework builds
        return framework_app
    return Path(sys.executable).resolve()  # Homebrew, uv, venv-only builds


def parse_listapps(text: str) -> dict[str, str]:
    """Map app path/bundle id → 'allow' | 'block' from `socketfilterfw --listapps`."""
    rules: dict[str, str] = {}
    current: str | None = None
    for line in text.splitlines():
        m = re.match(r"^\s*\d+\s*:\s*(.+?)\s*$", line)
        if m:
            current = m.group(1)
            continue
        if current and "incoming connections" in line.lower():
            rules[current] = "block" if "block" in line.lower() else "allow"
            current = None
    return rules


def _run(args: list[str]) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=10, shell=False,
                              stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def macos_firewall_status(app: Path | None = None, *, runner=_run) -> FirewallStatus:
    if platform.system() != "Darwin":
        return FirewallStatus("not-macos", None, "not macOS")
    app = app or python_app_path()
    state_out = runner([SOCKETFILTERFW, "--getglobalstate"])
    if not state_out:
        return FirewallStatus("unknown", str(app), "could not query socketfilterfw")
    if "disabled" in state_out.lower() or "state = 0" in state_out.lower():
        return FirewallStatus("off", str(app), "macOS firewall is off")
    rules = parse_listapps(runner([SOCKETFILTERFW, "--listapps"]))
    rule = rules.get(str(app))
    if rule == "allow":
        return FirewallStatus("allowed", str(app), "incoming connections allowed")
    if rule == "block":
        return FirewallStatus("blocked", str(app), "incoming connections BLOCKED by a firewall rule")
    return FirewallStatus("no-rule", str(app),
                          "firewall is on and this Python has no rule — incoming connections will be dropped")


def firewall_fix_commands(app_path: str) -> list[str]:
    return [f'sudo {SOCKETFILTERFW} --add "{app_path}"', f'sudo {SOCKETFILTERFW} --unblockapp "{app_path}"']


def python_ok() -> bool:
    return sys.version_info[:2] >= MIN_PYTHON


LOCAL_NETWORK_HINT = (
    "This computer can't open connections to the TV (\"No route to host\"), although the TV is on the network. "
    "On macOS this is usually Local Network privacy: System Settings > Privacy & Security > Local Network > "
    "switch on the app you run qn85ctl from (Terminal, iTerm, your IDE…), then quit and reopen it. "
    "SDB can keep working meanwhile because the already-running sdb server has the permission."
)


def is_host_unreachable(exc: BaseException) -> bool:
    import errno

    return isinstance(exc, OSError) and exc.errno == errno.EHOSTUNREACH


def tcp_probe(host: str, port: int, timeout: float = 2.0) -> OSError | None:
    """Return None if a TCP connection opens, else the OSError (read-only: connects and closes)."""
    import socket

    try:
        with socket.create_connection((host, port), timeout=timeout):
            return None
    except OSError as e:
        return e

