"""SDB abstraction with a strict operation allowlist.

Retail Samsung TVs have no interactive shell and no root, so this client never
offers "run an arbitrary remote command". Every invocation is one of the named
operations below, each with a fixed argv template and a validator for its
single variable argument. Arguments are passed as an argv list with
shell=False; nothing is ever concatenated into a command string.
"""

from __future__ import annotations

import datetime as dt
import enum
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from qn85ctl.core import config as cfgmod
from qn85ctl.core.exceptions import (
    DeviceNotFoundError,
    OperationNotAllowedError,
    SdbCommandError,
    SdbNotFoundError,
)
from qn85ctl.core.models import CommandResult, ProbeStatus
from qn85ctl.core.safety import redact, register_secret

APP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}:\d{1,5}$")


class Verification(enum.StrEnum):
    VERIFIED = "verified"  # confirmed on retail firmware (reference device: QN85B, Tizen 6.5)
    PROBE_ONLY = "probe-only"  # harmless, used only to probe capabilities
    UNVERIFIED = "unverified"  # exists in Tizen tooling, NOT confirmed here


@dataclass(frozen=True, slots=True)
class Operation:
    key: str
    template: tuple[str, ...]  # "{arg}" marks the single variable argument
    description: str
    verification: Verification
    needs_device: bool = True
    mutating: bool = False
    sensitive_output: bool = False
    arg_validator: Callable[[str], bool] | None = None
    timeout: float = 30.0


def _valid_app_id(v: str) -> bool:
    return bool(APP_ID_RE.match(v))


def _valid_host_port(v: str) -> bool:
    if not HOST_RE.match(v):
        return False
    port = int(v.rsplit(":", 1)[1])
    return 0 < port < 65536 and port != cfgmod.MAC_SDB_SERVER_PORT


OPERATIONS: dict[str, Operation] = {
    op.key: op
    for op in [
        Operation("version", ("version",), "SDB client version", Verification.VERIFIED, needs_device=False),
        Operation("devices", ("devices",), "List attached devices", Verification.VERIFIED, needs_device=False),
        Operation(
            "connect", ("connect", "{arg}"), "Connect to TV sdbd", Verification.VERIFIED,
            needs_device=False, arg_validator=_valid_host_port, timeout=20,
        ),
        Operation(
            "disconnect", ("disconnect", "{arg}"), "Disconnect from TV", Verification.VERIFIED,
            needs_device=False, arg_validator=_valid_host_port,
        ),
        Operation("get_state", ("get-state",), "Device state", Verification.VERIFIED, timeout=15),
        Operation("get_serialno", ("get-serialno",), "Device serial", Verification.VERIFIED, timeout=15),
        Operation("capability", ("capability",), "sdbd capability list", Verification.VERIFIED),
        Operation("vd_applist", ("shell", "0", "vd_applist"), "User application inventory", Verification.VERIFIED, timeout=60),
        Operation("applist", ("shell", "0", "applist"), "Full app/service package catalog", Verification.VERIFIED, timeout=60),
        Operation(
            "was_execute", ("shell", "0", "was_execute", "{arg}"), "Launch an application",
            Verification.VERIFIED, mutating=True, arg_validator=_valid_app_id, timeout=30,
        ),
        Operation(
            "getduid", ("shell", "0", "getduid"), "Device unique ID (sensitive)", Verification.VERIFIED,
            sensitive_output=True,
        ),
        # Unverified on this firmware: present in Tizen tooling but never confirmed here.
        Operation(
            "kill", ("shell", "0", "kill", "{arg}"), "Terminate an application", Verification.UNVERIFIED,
            mutating=True, arg_validator=_valid_app_id,
        ),
        Operation(
            "vd_appuninstall", ("shell", "0", "vd_appuninstall", "{arg}"), "Uninstall an application",
            Verification.UNVERIFIED, mutating=True, arg_validator=_valid_app_id,
        ),
        # Probe-only, read-only operations (results observed during Stage A noted in comments).
        Operation("probe_shell_uptime", ("shell", "uptime"), "Plain shell: uptime", Verification.PROBE_ONLY, timeout=15),
        Operation("probe_shell_meminfo", ("shell", "cat", "/proc/meminfo"), "Plain shell: /proc/meminfo", Verification.PROBE_ONLY, timeout=15),
        Operation("probe_shell_id", ("shell", "id"), "Plain shell: id", Verification.PROBE_ONLY, timeout=15),
        Operation("probe_shell_df", ("shell", "df", "-h", "/opt"), "Plain shell: df -h /opt", Verification.PROBE_ONLY, timeout=15),
        Operation("probe_app_launcher_s", ("shell", "app_launcher", "-S"), "app_launcher -S (running apps)", Verification.PROBE_ONLY, timeout=15),
        Operation(
            "probe_appid2pid", ("shell", "0", "appid2pid", "{arg}"), "appid2pid for an app id",
            Verification.PROBE_ONLY, arg_validator=_valid_app_id, timeout=15,
        ),
        Operation("probe_vd_appinfo", ("shell", "0", "vd_appinfo"), "vd_appinfo", Verification.PROBE_ONLY, timeout=15),
        Operation(
            "probe_pull_meminfo", ("pull", "/proc/meminfo", "{arg}"), "File pull of /proc/meminfo",
            Verification.PROBE_ONLY, arg_validator=lambda v: Path(v).is_absolute(), timeout=15,
        ),
    ]
}

_SERVER_RESTART_MARKERS = ("daemon not running", "starting it now", "daemon started successfully")
_DISCONNECT_MARKERS = ("device not found", "device offline", "no devices", "unable to connect", "error: closed", "target not found")
_PERMISSION_MARKERS = ("permission denied", "cannot pull", "not permitted", "operation not allowed", "access denied")
_UNSUPPORTED_MARKERS = ("closed", "unknown command", "not supported", "not found", "invalid command")


def classify(result: CommandResult) -> ProbeStatus:
    """Classify a result. rc=0 with empty stdout is EMPTY_RESULT, never success."""
    if result.timed_out:
        return ProbeStatus.TIMEOUT
    text = (result.stdout + "\n" + result.stderr).lower()
    if any(m in text for m in _PERMISSION_MARKERS):
        return ProbeStatus.PERMISSION_DENIED
    if any(m in text for m in _DISCONNECT_MARKERS):
        return ProbeStatus.UNKNOWN  # a lost connection says nothing about the operation
    if result.returncode == 0:
        return ProbeStatus.EMPTY_RESULT if result.empty else ProbeStatus.SUPPORTED
    if any(m in text for m in _UNSUPPORTED_MARKERS):
        return ProbeStatus.UNSUPPORTED
    return ProbeStatus.UNKNOWN


def locate_sdb(configured: str | None = None) -> Path:
    candidates: list[Path] = []
    if env := os.environ.get("QN85CTL_SDB"):
        candidates.append(Path(env))
    if configured:
        candidates.append(Path(configured))
    if found := shutil.which("sdb"):
        candidates.append(Path(found))
    if found := shutil.which("sdb.exe"):
        candidates.append(Path(found))
    home = Path.home()
    candidates += [
        # Tizen VS Code extension (macOS/Linux) and Tizen Studio defaults
        home / ".tizen-extension-platform/server/sdktools/data/tools/sdb",
        home / "tizen-studio/tools/sdb",
        Path("/opt/tizen-studio/tools/sdb"),
        Path("C:/tizen-studio/tools/sdb.exe"),
        home / "tizen-studio/tools/sdb.exe",
        # Apps2Samsung (macOS)
        Path("/Applications/Apps2Samsung.app/Contents/Resources/sdb"),
        Path("/Applications/Apps2Samsung.app/Contents/MacOS/sdb"),
    ]
    for c in candidates:
        if c.is_file() and os.access(c, os.X_OK):
            return c
    raise SdbNotFoundError(
        "sdb executable not found. Install Tizen Studio or the Tizen VS Code extension, "
        "add sdb to PATH, or set QN85CTL_SDB=/path/to/sdb. See docs/getting-started.md."
    )


TRANSIENT_MARKERS = ("protocol fault", "device offline", "connection reset", "error: closed", "target not found")
TRANSCRIPT_KEEP_DAYS = 14


def _is_transient(r: CommandResult) -> bool:
    if r.timed_out or r.server_restarted:
        return True
    text = (r.stdout + "\n" + r.stderr).lower()
    return r.returncode not in (0, None) and any(m in text for m in TRANSIENT_MARKERS)


Runner = Callable[..., subprocess.CompletedProcess]


class SdbClient:
    """Executes allowlisted operations; records redacted transcripts."""

    def __init__(
        self,
        sdb_path: Path | str,
        serial: str | None = None,
        *,
        runner: Runner = subprocess.run,
        transcript: bool = True,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        retry_delay: float = 1.0,
    ):
        self.sdb_path = str(sdb_path)
        self.serial = serial
        self._runner = runner
        self._clock = clock
        self._sleep = sleep
        self.retry_delay = retry_delay
        self.retries = 0  # how many transient retries happened (for diagnostics/tests)
        self._transcript_path = None
        if transcript:
            tdir = cfgmod.transcripts_dir()
            self._transcript_path = tdir / f"sdb-{dt.datetime.now():%Y%m%d}.log"
            _rotate_transcripts(tdir)

    # -- building -------------------------------------------------------
    def build_args(self, key: str, arg: str | None = None) -> list[str]:
        op = OPERATIONS.get(key)
        if op is None:
            raise OperationNotAllowedError(f"Operation '{key}' is not on the allowlist.")
        has_slot = "{arg}" in op.template
        if has_slot and arg is None:
            raise OperationNotAllowedError(f"Operation '{key}' requires an argument.")
        if not has_slot and arg is not None:
            raise OperationNotAllowedError(f"Operation '{key}' takes no argument.")
        if has_slot and (op.arg_validator is None or not op.arg_validator(arg)):
            raise OperationNotAllowedError(f"Argument {arg!r} rejected for operation '{key}'.")
        argv = [self.sdb_path]
        if op.needs_device:
            if not self.serial:
                raise DeviceNotFoundError("No device selected. Run `qn85ctl devices` / `qn85ctl connect`.")
            argv += ["-s", self.serial]
        argv += [arg if part == "{arg}" else part for part in op.template]
        return argv

    # -- executing ------------------------------------------------------
    def run(self, key: str, arg: str | None = None, *, allow_unverified: bool = False) -> CommandResult:
        """Run an allowlisted operation.

        Read-only operations are retried ONCE on transient failures (timeout,
        sdb server restart, protocol fault). Mutating operations are never
        retried: a launch must not be issued twice.
        """
        argv = self.build_args(key, arg)
        op = OPERATIONS[key]
        if op.verification is Verification.UNVERIFIED and not allow_unverified:
            raise OperationNotAllowedError(
                f"Operation '{key}' ({op.description}) has not been verified on this TV and is disabled."
            )
        result = self._execute(key, op, argv)
        if not op.mutating and _is_transient(result):
            self.retries += 1
            self._sleep(self.retry_delay)
            result = self._execute(key, op, argv)
        return result

    def _execute(self, key: str, op: Operation, argv: list[str]) -> CommandResult:
        start = self._clock()
        try:
            # stdin=DEVNULL: `sdb shell` otherwise forwards (and can raw-mode) the user's terminal,
            # swallowing input meant for qn85ctl's own prompts.
            cp = self._runner(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=op.timeout, shell=False, stdin=subprocess.DEVNULL)
            result = CommandResult(argv, cp.returncode, cp.stdout or "", cp.stderr or "", (self._clock() - start) * 1000)
        except subprocess.TimeoutExpired as e:
            out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
            err = e.stderr.decode() if isinstance(e.stderr, bytes) else (e.stderr or "")
            result = CommandResult(argv, None, out, err, (self._clock() - start) * 1000, timed_out=True)
        except (FileNotFoundError, PermissionError) as e:
            raise SdbNotFoundError(f"cannot execute sdb at {self.sdb_path}: {e}") from e
        combined = (result.stdout + result.stderr).lower()
        result.server_restarted = any(m in combined for m in _SERVER_RESTART_MARKERS)
        if op.sensitive_output:
            for line in result.stdout.splitlines():
                if line.strip():
                    register_secret(line.strip())
        self._write_transcript(key, result)
        return result

    def run_checked(self, key: str, arg: str | None = None) -> CommandResult:
        """Run and raise SdbCommandError on timeout, disconnect, failure or empty output."""
        r = self.run(key, arg)
        combined = (r.stdout + "\n" + r.stderr).lower()
        if r.timed_out:
            raise SdbCommandError(f"sdb '{key}' timed out after {r.duration_ms:.0f} ms", r)
        if any(m in combined for m in _DISCONNECT_MARKERS):
            raise DeviceNotFoundError(f"Device disconnected or unreachable during '{key}': {redact(r.stderr.strip() or r.stdout.strip())}")
        if r.returncode != 0:
            raise SdbCommandError(f"sdb '{key}' failed (exit {r.returncode}): {redact(r.stderr.strip())}", r)
        if r.empty:
            raise SdbCommandError(f"sdb '{key}' returned exit 0 but no output — not treated as success", r)
        return r

    def _write_transcript(self, key: str, r: CommandResult) -> None:
        if not self._transcript_path:
            return
        try:
            self._append_transcript(key, r)
        except OSError:
            pass  # a full disk or permissions problem must never break a diagnostic command

    def _append_transcript(self, key: str, r: CommandResult) -> None:
        assert self._transcript_path is not None
        with self._transcript_path.open("a", encoding="utf-8") as fh:
            fh.write(
                f"--- {dt.datetime.now().isoformat(timespec='seconds')} op={key} rc={r.returncode} "
                f"timeout={r.timed_out} restart={r.server_restarted} {r.duration_ms:.0f}ms\n"
                f"argv: {redact(' '.join(r.args[1:]))}\n"
                f"stdout:\n{redact(r.stdout)[:4000]}\nstderr:\n{redact(r.stderr)[:2000]}\n"
            )


def _rotate_transcripts(tdir: Path, keep_days: int = TRANSCRIPT_KEEP_DAYS) -> None:
    cutoff = time.time() - keep_days * 86400
    for p in tdir.glob("sdb-*.log"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
        except OSError:
            pass
