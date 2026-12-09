"""Standalone one-file HTTP server, run by a *different* Python interpreter.

Why: on macOS the Application Firewall may drop incoming connections to the
Python running qn85ctl (e.g. pyenv builds with a linker-generated ad-hoc
signature can't get a firewall rule), while Apple's /usr/bin/python3 is
allowed. qn85ctl then runs this file with that interpreter:

    /usr/bin/python3 -I helper_server.py --bind IP --port 0 --file PATH --token T --mime M

Same guarantees as cast/server.py: one file, random secret path, private LAN
address only, HEAD + byte ranges. Protocol on stdout (one JSON object per line):
    {"listening": <port>}                          once, when ready
    {"ip": "...", "method": "GET", "code": 206}    per request

Must stay compatible with Python 3.9 and the standard library only; it must
not import qn85ctl.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import socketserver
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

CHUNK = 256 * 1024


def parse_range(header, size):
    if not header or not header.startswith("bytes=") or "," in header:
        return None
    a, _, b = header[6:].strip().partition("-")
    try:
        if a == "":
            n = int(b)
            return (max(0, size - n), size - 1) if n > 0 else None
        start = int(a)
        end = int(b) if b else size - 1
    except ValueError:
        return None
    if start >= size or start > end:
        raise ValueError("unsatisfiable")
    return start, min(end, size - 1)


def emit(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


class Server(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True

    def server_bind(self):  # skip HTTPServer's reverse-DNS lookup (can stall for seconds)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):  # dropped connections: no tracebacks
        pass


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--bind", required=True)
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--file", required=True)
    ap.add_argument("--token", required=True)
    ap.add_argument("--mime", default="application/octet-stream")
    a = ap.parse_args(argv)

    ip = ipaddress.ip_address(a.bind)
    if not ip.is_private or ip.is_unspecified:
        sys.exit("refusing to bind to a non-private address")
    path = os.path.realpath(a.file)
    if not os.path.isfile(path):
        sys.exit("not a file")
    size = os.path.getsize(path)
    url_path = "/" + a.token + "/" + urllib.parse.quote(os.path.basename(path))

    class H(BaseHTTPRequestHandler):
        server_version = "qn85ctl-cast"

        def log_message(self, fmt, *args):
            pass

        def _serve(self, body):
            ip_ = self.client_address[0]
            if self.path.split("?", 1)[0] != url_path:
                self.send_error(404)
                emit({"ip": ip_, "method": self.command, "code": 404})
                return
            try:
                rng = parse_range(self.headers.get("Range"), size)
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                emit({"ip": ip_, "method": self.command, "code": 416})
                return
            start, end = rng or (0, size - 1)
            code = 206 if rng else 200
            self.send_response(code)
            self.send_header("Content-Type", a.mime)
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("transferMode.dlna.org", "Interactive" if a.mime.startswith("image/") else "Streaming")
            if rng:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            emit({"ip": ip_, "method": self.command, "code": code})
            if not body or size == 0:
                return
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(CHUNK, left))
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        return
                    left -= len(chunk)

        def do_GET(self):
            self._serve(True)

        def do_HEAD(self):
            self._serve(False)

    httpd = Server((a.bind, a.port), H)
    emit({"listening": httpd.server_address[1]})
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
