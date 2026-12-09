"""HTTP receiver for measurements posted by the Tizen Monitor companion app.

Security:
  * binds only to this computer's private LAN IPv4 (never 0.0.0.0, never public);
  * requires a random per-session token (X-QN85-Token header, constant-time check);
  * accepts only POST /v1/samples with a strictly validated JSON schema, ≤64 KiB;
  * no identifiers (DUID, accounts) are accepted — unknown keys are rejected.
"""

from __future__ import annotations

import datetime as dt
import errno
import hmac
import ipaddress
import json
import os
import secrets
import signal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from qn85ctl.core import config as cfgmod
from qn85ctl.core.db import Store
from qn85ctl.core.exceptions import MeasurementValidationError, Qn85Error
from qn85ctl.core.models import Provenance

MAX_BODY = 64 * 1024
MAX_SAMPLES = 500
MAX_RAM = 64 * 2**30
MAX_SKEW_S = 24 * 3600
SAMPLE_KEYS = {"ts", "total_memory", "available_memory", "cpu_load", "errors"}
REQUIRED = {"ts"}
DEFAULT_PORT = 8765


def status_path() -> Path:
    return cfgmod.home_dir() / "monitor.json"


def validate_payload(obj: object, *, now: dt.datetime | None = None) -> list[dict]:
    now = now or dt.datetime.now(dt.UTC)
    if not isinstance(obj, dict) or set(obj) != {"v", "samples"} or obj["v"] != 1:
        raise MeasurementValidationError("payload must be {'v': 1, 'samples': [...]}")
    samples = obj["samples"]
    if not isinstance(samples, list) or not 1 <= len(samples) <= MAX_SAMPLES:
        raise MeasurementValidationError(f"samples must be a list of 1..{MAX_SAMPLES}")
    out = []
    for i, s in enumerate(samples):
        if not isinstance(s, dict):
            raise MeasurementValidationError(f"sample {i} is not an object")
        extra = set(s) - SAMPLE_KEYS
        if extra:
            raise MeasurementValidationError(f"sample {i} has unexpected keys {sorted(extra)}")
        if not REQUIRED <= set(s):
            raise MeasurementValidationError(f"sample {i} missing 'ts'")
        ts = s["ts"]
        if not isinstance(ts, int) or isinstance(ts, bool):
            raise MeasurementValidationError(f"sample {i}: ts must be epoch milliseconds (int)")
        when = dt.datetime.fromtimestamp(ts / 1000, dt.UTC)
        if abs((when - now).total_seconds()) > MAX_SKEW_S:
            raise MeasurementValidationError(f"sample {i}: ts too far from receiver clock")
        tot, av, cpu = s.get("total_memory"), s.get("available_memory"), s.get("cpu_load")
        for name, v in (("total_memory", tot), ("available_memory", av)):
            if v is not None and (not isinstance(v, int) or isinstance(v, bool) or not 0 < v <= MAX_RAM):
                raise MeasurementValidationError(f"sample {i}: {name} out of range")
        if tot is not None and av is not None and av > tot:
            raise MeasurementValidationError(f"sample {i}: available_memory > total_memory")
        if cpu is not None and (not isinstance(cpu, (int, float)) or isinstance(cpu, bool) or not 0.0 <= cpu <= 1.0):
            raise MeasurementValidationError(f"sample {i}: cpu_load must be 0..1")
        errs = s.get("errors", [])
        if not isinstance(errs, list) or len(errs) > 20 or not all(isinstance(e, str) and len(e) <= 200 for e in errs):
            raise MeasurementValidationError(f"sample {i}: errors must be ≤20 short strings")
        out.append({"ts": when.isoformat(timespec="milliseconds"), "total_memory": tot,
                    "available_memory": av, "cpu_load": cpu, "errors": errs})
    return out


def store_samples(store: Store, samples: list[dict], serial: str | None) -> int:
    n = 0
    for s in samples:
        note = "; ".join(s["errors"])[:500]
        for metric, key, unit in (("mem_total_bytes", "total_memory", "B"),
                                  ("mem_available_bytes", "available_memory", "B"),
                                  ("cpu_load_ratio", "cpu_load", "ratio")):
            if s[key] is not None:
                store.add_measurement(metric, float(s[key]), unit, Provenance.MEASURED_TIZEN_API,
                                      source="companion:tizen.systeminfo", note=note, serial=serial, ts=s["ts"])
                n += 1
        if s["errors"]:
            store.add_measurement("companion_api_error", None, "", Provenance.MEASURED_TIZEN_API,
                                  source="companion", note=note, serial=serial, ts=s["ts"])
    return n


def make_handler(token: str, db_path: Path, serial: str | None, log):
    class Handler(BaseHTTPRequestHandler):
        server_version = "qn85ctl-monitor"
        sys_version = ""

        def log_message(self, fmt, *args):  # route to our logger, never echo bodies
            log(f"{self.client_address[0]} {fmt % args}")

        def _send(self, code: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(data)

        def _authorized(self) -> bool:
            got = self.headers.get("X-QN85-Token", "")
            return hmac.compare_digest(got.encode(), token.encode())

        def do_OPTIONS(self):  # CORS preflight from the Tizen web runtime
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "POST, GET")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-QN85-Token")
            self.send_header("Access-Control-Max-Age", "600")
            self.end_headers()

        def do_GET(self):
            if self.path != "/v1/ping":
                return self._send(404, {"error": "not found"})
            if not self._authorized():
                return self._send(401, {"error": "bad token"})
            self._send(200, {"ok": True})

        def do_POST(self):
            if self.path != "/v1/samples":
                return self._send(404, {"error": "not found"})
            if not self._authorized():
                return self._send(401, {"error": "bad token"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self._send(400, {"error": "bad length"})
            if not 0 < length <= MAX_BODY:
                return self._send(413, {"error": "body too large or empty"})
            try:
                obj = json.loads(self.rfile.read(length))
                samples = validate_payload(obj)
            except (json.JSONDecodeError, UnicodeDecodeError):
                return self._send(400, {"error": "invalid JSON"})
            except MeasurementValidationError as e:
                return self._send(422, {"error": str(e)})
            with Store(db_path) as store:
                n = store_samples(store, samples, serial)
            log(f"stored {len(samples)} sample(s), {n} values")
            self._send(200, {"stored": len(samples)})

    return Handler


MACOS_FIREWALL_HINT = (
    "connection dropped before the request could be read — usually the macOS Application Firewall "
    "blocking this Python. Allow it: System Settings > Network > Firewall > Options, or "
    "`sudo /usr/libexec/ApplicationFirewall/socketfilterfw --add <Python.app> --unblockapp <Python.app>`"
)
GENERIC_FIREWALL_HINT = (
    "connection dropped before the request could be read — usually a firewall on this computer "
    "blocking incoming connections to this Python on the receiver port. Allow it for your private network."
)


def firewall_hint() -> str:
    import platform

    return MACOS_FIREWALL_HINT if platform.system() == "Darwin" else GENERIC_FIREWALL_HINT


# Compared by name: the numeric values differ by OS (ENOTCONN is 57 on macOS, 107 on Linux).
_DROPPED = (errno.ENOTCONN, errno.ECONNRESET, errno.EPIPE)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    log = staticmethod(print)

    def handle_error(self, request, client_address):
        import sys

        exc = sys.exc_info()[1]
        if isinstance(exc, OSError) and exc.errno in _DROPPED:
            self.log(f"{client_address[0]}: {firewall_hint() if exc.errno == errno.ENOTCONN else exc.strerror}")
        else:
            self.log(f"{client_address[0]}: request failed: {exc!r}")

    def server_bind(self):
        # HTTPServer.server_bind() does a reverse-DNS lookup (socket.getfqdn) that can
        # stall for tens of seconds on home LANs. We don't need the hostname.
        import socketserver

        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name, self.server_port = host, port


def resolve_bind_host(tv_host: str | None, override: str | None = None) -> str:
    from qn85ctl.discovery.devices import local_private_ipv4

    host = override or local_private_ipv4(tv_host or "192.168.0.1")
    if not host:
        raise Qn85Error("Could not determine this computer's private LAN address.")
    ip = ipaddress.ip_address(host)
    if not ip.is_private or ip.is_loopback or ip.is_unspecified:
        raise Qn85Error(f"Refusing to bind to {host}: only a private LAN address is allowed.")
    return host


def serve(bind_host: str, port: int, serial: str | None, log=print) -> None:
    token = secrets.token_urlsafe(24)
    try:
        httpd = _Server((bind_host, port), make_handler(token, cfgmod.db_path(), serial, log))
    except OSError as e:
        raise Qn85Error(f"Cannot listen on {bind_host}:{port}: {e.strerror}. Try another --port.") from e
    httpd.log = log
    sp = status_path()
    sp.write_text(json.dumps({"pid": os.getpid(), "host": bind_host, "port": httpd.server_address[1],
                              "token": token, "started": dt.datetime.now(dt.UTC).isoformat()}))
    sp.chmod(0o600)
    log(f"Receiver listening on http://{bind_host}:{httpd.server_address[1]}/v1/samples")
    log(f"Token (enter it in the Tizen Monitor app settings): {token}")
    log("Press Ctrl+C to stop.")

    def _term(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _term)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        sp.unlink(missing_ok=True)
        log("Receiver stopped.")


def read_status() -> dict | None:
    sp = status_path()
    if not sp.exists():
        return None
    st = json.loads(sp.read_text())
    try:
        os.kill(st["pid"], 0)
    except ProcessLookupError:
        sp.unlink(missing_ok=True)  # stale status file from a crashed receiver
        return None
    except PermissionError:
        pass  # process exists but belongs to another user; treat as running
    return st


def stop() -> bool:
    st = read_status()
    if not st:
        return False
    os.kill(st["pid"], signal.SIGTERM)
    return True
