"""Serve exactly one local file to the TV, briefly, on the private LAN.

* binds only to this computer's private LAN IPv4 (never 0.0.0.0);
* the URL contains a random secret path segment; nothing else is served;
* supports HEAD and byte ranges (needed for video seeking);
* `self_check()` fetches the file over the LAN address first: if the local
  firewall drops connections, we find out before telling the TV to play.
"""

from __future__ import annotations

import secrets
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from qn85ctl.cast.dlna import CastError
from qn85ctl.monitor.receiver import _Server

CHUNK = 256 * 1024


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """Return (start, end) inclusive for a single 'bytes=' range, or None for the whole file."""
    if not header or not header.startswith("bytes=") or "," in header:
        return None
    a, _, b = header[6:].strip().partition("-")
    try:
        if a == "":  # suffix: last N bytes
            n = int(b)
            return (max(0, size - n), size - 1) if n > 0 else None
        start = int(a)
        end = int(b) if b else size - 1
    except ValueError:
        return None
    if start >= size or start > end:
        raise ValueError("unsatisfiable")
    return start, min(end, size - 1)


class OneFileServer:
    def __init__(self, path: Path, bind_host: str, port: int = 0, mime: str = "application/octet-stream",
                 log=print):
        self.path = Path(path).resolve()
        if not self.path.is_file():
            raise CastError(f"Not a file: {path}")
        self.size = self.path.stat().st_size
        self.mime, self.log = mime, log
        self.token = secrets.token_urlsafe(12)
        self.url_path = f"/{self.token}/{urllib.parse.quote(self.path.name)}"
        self.fetches: list[tuple[str, str, int]] = []  # (client ip, method, status)
        try:
            self.httpd = _Server((bind_host, port), self._handler())
        except OSError as e:
            raise CastError(f"Could not listen on {bind_host}:{port}: {e}") from e
        self.httpd.log = lambda m: self.log(m)
        self.host, self.port = self.httpd.server_address[:2]
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}{self.url_path}"

    def _handler(self):
        srv = self

        class H(BaseHTTPRequestHandler):
            server_version = "qn85ctl-cast"

            def log_message(self, fmt, *args):  # recorded in srv.fetches instead
                pass

            def _serve(self, body: bool) -> None:
                if self.path.split("?", 1)[0] != srv.url_path:
                    self.send_error(404)
                    srv.fetches.append((self.client_address[0], self.command, 404))
                    return
                try:
                    rng = parse_range(self.headers.get("Range"), srv.size)
                except ValueError:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{srv.size}")
                    self.end_headers()
                    srv.fetches.append((self.client_address[0], self.command, 416))
                    return
                start, end = rng or (0, srv.size - 1)
                code = 206 if rng else 200
                self.send_response(code)
                self.send_header("Content-Type", srv.mime)
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("transferMode.dlna.org", "Streaming" if not srv.mime.startswith("image/") else "Interactive")
                if rng:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{srv.size}")
                self.end_headers()
                srv.fetches.append((self.client_address[0], self.command, code))
                if not body or srv.size == 0:
                    return
                with open(srv.path, "rb") as f:
                    f.seek(start)
                    left = end - start + 1
                    while left > 0:
                        chunk = f.read(min(CHUNK, left))
                        if not chunk:
                            break
                        try:
                            self.wfile.write(chunk)
                        except (BrokenPipeError, ConnectionResetError):
                            return  # the TV often aborts and re-requests with a range
                        left -= len(chunk)

            def do_GET(self):
                self._serve(True)

            def do_HEAD(self):
                self._serve(False)

        return H

    def start(self) -> OneFileServer:
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def self_check(self, timeout: float = 4.0) -> None:
        """Fetch our own URL over the LAN address. Fails when the local firewall drops inbound connections."""
        req = urllib.request.Request(self.url, method="HEAD")  # noqa: S310 — our own http:// URL
        # Silence the server while checking: a dropped connection is logged from the handler thread, possibly
        # after we return, and the CastError below already explains it. Restore logging only on success.
        loud, self.httpd.log = self.httpd.log, (lambda m: None)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
                if r.status != 200:
                    raise CastError(f"Self-check got HTTP {r.status}")
            self.httpd.log = loud
        except CastError:
            raise
        except OSError as e:
            raise CastError(
                "Connections to this computer are being dropped, so the TV couldn't fetch the file "
                f"({e}). On macOS: allow incoming connections for the Python running qn85ctl "
                "(see `qn85ctl doctor` for the exact commands)."
            ) from e
        finally:
            self.fetches.clear()  # don't count the self-check as a TV fetch

    def tv_fetches(self, tv_host: str) -> int:
        return sum(1 for ip, _, code in self.fetches if ip == tv_host and code in (200, 206))

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def __enter__(self) -> OneFileServer:
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()


def file_size_human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)



# --------------------------------------------------------------------------- fallback: helper process
APPLE_PYTHON = "/usr/bin/python3"
HELPER_SCRIPT = Path(__file__).with_name("helper_server.py")


def apple_python() -> str | None:
    """Apple's /usr/bin/python3, if usable without side effects (macOS only).

    It is a shim: without the Command Line Tools, running it pops an install dialog, so check first.
    """
    import platform
    import subprocess

    if platform.system() != "Darwin" or not Path(APPLE_PYTHON).exists():
        return None
    try:
        r = subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True, text=True, timeout=5,
                           shell=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return APPLE_PYTHON if r.returncode == 0 else None


class HelperFileServer:
    """Same interface as OneFileServer, but the HTTP server runs in another interpreter (helper_server.py)."""

    def __init__(self, path: Path, bind_host: str, port: int = 0, mime: str = "application/octet-stream",
                 interpreter: str = APPLE_PYTHON, log=print, ready_timeout: float = 8.0):
        self.path = Path(path).resolve()
        if not self.path.is_file():
            raise CastError(f"Not a file: {path}")
        self.size = self.path.stat().st_size
        self.mime, self.log, self.interpreter = mime, log, interpreter
        self.host, self._port_req, self._ready_timeout = bind_host, port, ready_timeout
        self.token = secrets.token_urlsafe(12)
        self.url_path = f"/{self.token}/{urllib.parse.quote(self.path.name)}"
        self.fetches: list[tuple[str, str, int]] = []
        self.port: int | None = None
        self._proc = None
        self._counting = True

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}{self.url_path}"

    def start(self) -> HelperFileServer:
        import json
        import queue
        import subprocess

        argv = [self.interpreter, "-I", str(HELPER_SCRIPT), "--bind", self.host, "--port", str(self._port_req),
                "--file", str(self.path), "--token", self.token, "--mime", self.mime]
        try:
            self._proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,  # noqa: S603
                                          stdin=subprocess.DEVNULL, text=True, shell=False)
        except OSError as e:
            raise CastError(f"Could not start the helper server with {self.interpreter}: {e}") from e
        ready: queue.Queue = queue.Queue()

        def reader():
            for line in self._proc.stdout:
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if "listening" in msg:
                    ready.put(int(msg["listening"]))
                elif self._counting:
                    self.fetches.append((msg.get("ip", ""), msg.get("method", ""), int(msg.get("code", 0))))
            ready.put(None)

        threading.Thread(target=reader, daemon=True).start()
        try:
            port = ready.get(timeout=self._ready_timeout)
        except queue.Empty:
            port = None
        if port is None:
            err = ""
            if self._proc.poll() is not None and self._proc.stderr:
                err = self._proc.stderr.read()[-300:].strip()
            self.close()
            raise CastError(f"The helper server didn't start ({self.interpreter}). {err}".strip())
        self.port = port
        return self

    def self_check(self, timeout: float = 4.0) -> None:
        req = urllib.request.Request(self.url, method="HEAD")  # noqa: S310 — our own http:// URL
        self._counting = False
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
                if r.status != 200:
                    raise CastError(f"Self-check got HTTP {r.status}")
        except CastError:
            raise
        except OSError as e:
            raise CastError(f"The helper server ({self.interpreter}) is blocked too: {e}") from e
        finally:
            import time

            time.sleep(0.2)  # let the helper's log line for the self-check arrive before counting resumes
            self.fetches.clear()
            self._counting = True

    def tv_fetches(self, tv_host: str) -> int:
        return sum(1 for ip, _, code in self.fetches if ip == tv_host and code in (200, 206))

    def close(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                self._proc.kill()

    def __enter__(self) -> HelperFileServer:
        return self.start() if self.port is None else self

    def __exit__(self, *exc) -> None:
        self.close()
