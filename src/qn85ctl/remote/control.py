"""Samsung TV remote-control channel (wss://<tv>:8002/api/v2/channels/samsung.remote.control).

Lets tests press remote keys like a person would (Home, Back, arrows), so e2e
runs need no human. Design rules:

  * **Key allowlist.** Only navigation keys in SAFE_KEYS can be sent. Power,
    volume/mute, digits, Menu/Info and anything that can reach service menus,
    factory settings or a reset are refused.
  * **Pairing is explicit.** The first connection makes the TV show an
    "Allow / Deny" prompt; the token it returns is stored in config (chmod 600),
    registered as a secret and never printed. `qn85ctl remote unpair` forgets it;
    the TV's own list is under Settings > General > External Device Manager >
    Device Connection Manager > Device List.
  * **Private IPs only.** The TV presents a self-signed certificate, so it can't
    be verified; we connect only to private IP literals on the LAN.

Standard library only: a minimal RFC 6455 client (text frames, ping/pong, close).
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import socket
import ssl
import struct
import time
from dataclasses import dataclass, field

from qn85ctl.core.exceptions import Qn85Error
from qn85ctl.core.safety import register_secret

REMOTE_PORT = 8002
CLIENT_NAME = "qn85ctl"
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

# Navigation only. Deliberately absent: KEY_POWER/POWEROFF, KEY_MUTE/VOL*, KEY_0-9,
# KEY_MENU, KEY_INFO, KEY_FACTORY, KEY_3SPEED, KEY_SOURCE (input switching can
# interrupt a console session) and every other key.
SAFE_KEYS = frozenset({
    "KEY_HOME", "KEY_RETURN", "KEY_EXIT",
    "KEY_UP", "KEY_DOWN", "KEY_LEFT", "KEY_RIGHT", "KEY_ENTER",
})


class RemoteError(Qn85Error):
    pass


class RemoteNotPairedError(RemoteError):
    pass


def _check_host(host: str) -> None:
    ip = ipaddress.ip_address(host)
    if not ip.is_private or ip.is_loopback:
        raise RemoteError(f"Refusing remote-control connection to {host}: only private LAN TVs are allowed.")


def key_command(key: str) -> str:
    if key not in SAFE_KEYS:
        raise RemoteError(f"Key {key!r} is not in the safe navigation allowlist: {', '.join(sorted(SAFE_KEYS))}")
    return json.dumps({"method": "ms.remote.control", "params": {
        "Cmd": "Click", "DataOfCmd": key, "Option": "false", "TypeOfRemote": "SendRemoteKey"}})


def encode_frame(payload: bytes, opcode: int = 0x1, mask_key: bytes | None = None) -> bytes:
    """Client frames are always masked (RFC 6455 §5.3)."""
    mask_key = mask_key or os.urandom(4)
    n = len(payload)
    head = bytes([0x80 | opcode])
    if n < 126:
        head += bytes([0x80 | n])
    elif n < 1 << 16:
        head += bytes([0x80 | 126]) + struct.pack("!H", n)
    else:
        head += bytes([0x80 | 127]) + struct.pack("!Q", n)
    masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    return head + mask_key + masked


def decode_frame(buf: bytes) -> tuple[int, bytes, int] | None:
    """Return (opcode, payload, consumed) or None if buf holds no complete frame."""
    if len(buf) < 2:
        return None
    opcode, b1 = buf[0] & 0x0F, buf[1]
    n, i = b1 & 0x7F, 2
    if n == 126:
        if len(buf) < 4:
            return None
        n, i = struct.unpack("!H", buf[2:4])[0], 4
    elif n == 127:
        if len(buf) < 10:
            return None
        n, i = struct.unpack("!Q", buf[2:10])[0], 10
    mask = None
    if b1 & 0x80:
        if len(buf) < i + 4:
            return None
        mask, i = buf[i:i + 4], i + 4
    if len(buf) < i + n:
        return None
    data = buf[i:i + n]
    if mask:
        data = bytes(b ^ mask[j % 4] for j, b in enumerate(data))
    return opcode, data, i + n


def accept_key(client_key: str) -> str:
    return base64.b64encode(hashlib.sha1((client_key + _WS_GUID).encode()).digest()).decode()  # noqa: S324 — RFC 6455


@dataclass
class RemoteControl:
    host: str
    token: str | None = None
    timeout: float = 5.0
    _sock: socket.socket | None = field(default=None, repr=False)
    _buf: bytes = field(default=b"", repr=False)

    # ------------------------------------------------------------------ transport
    def _open(self) -> None:
        _check_host(self.host)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # TV uses a self-signed cert; private-IP only (see module doc)
        name = base64.b64encode(CLIENT_NAME.encode()).decode()
        path = f"/api/v2/channels/samsung.remote.control?name={name}"
        if self.token:
            path += f"&token={self.token}"
        raw = socket.create_connection((self.host, REMOTE_PORT), timeout=self.timeout)
        sock = ctx.wrap_socket(raw)
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall((
            f"GET {path} HTTP/1.1\r\nHost: {self.host}:{REMOTE_PORT}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = sock.recv(4096)
            if not chunk:
                raise RemoteError("TV closed the remote-control connection during the handshake.")
            head += chunk
            if len(head) > 16384:
                raise RemoteError("Oversized handshake response.")
        header, self._buf = head.split(b"\r\n\r\n", 1)
        lines = header.decode("latin-1").split("\r\n")
        if " 101 " not in lines[0] + " ":
            raise RemoteError(f"Remote-control handshake refused: {lines[0]}")
        hdrs = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:])}
        if hdrs.get("sec-websocket-accept") != accept_key(key):
            raise RemoteError("Remote-control handshake failed (bad Sec-WebSocket-Accept).")
        self._sock = sock

    def _recv_message(self, deadline: float) -> dict | None:
        assert self._sock is not None
        while True:
            fr = decode_frame(self._buf)
            if fr:
                opcode, data, used = fr
                self._buf = self._buf[used:]
                if opcode == 0x9:  # ping
                    self._sock.sendall(encode_frame(data, opcode=0xA))
                    continue
                if opcode == 0x8:
                    raise RemoteError("TV closed the remote-control channel.")
                if opcode == 0x1:
                    try:
                        return json.loads(data)
                    except ValueError:
                        continue
                continue
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            self._sock.settimeout(left)
            try:
                chunk = self._sock.recv(65536)
            except TimeoutError:
                return None
            if not chunk:
                raise RemoteError("TV closed the remote-control connection.")
            self._buf += chunk

    # ------------------------------------------------------------------ API
    def connect(self, wait_s: float = 30.0) -> str:
        """Open the channel; returns the token (new or existing). May trigger the TV's Allow prompt."""
        self._open()
        deadline = time.monotonic() + wait_s
        while True:
            msg = self._recv_message(deadline)
            if msg is None:
                self.close()
                raise RemoteNotPairedError(
                    "No answer from the TV. If an 'Allow' prompt appeared on the TV, accept it and try again.")
            event = msg.get("event")
            if event == "ms.channel.connect":
                tok = (msg.get("data") or {}).get("token") or self.token
                if tok:
                    register_secret(str(tok))
                    self.token = str(tok)
                return self.token or ""
            if event in {"ms.channel.unauthorized", "ms.channel.timeOut"}:
                self.close()
                raise RemoteNotPairedError("The TV denied remote control (prompt declined or timed out).")

    def press(self, key: str) -> None:
        if self._sock is None:
            raise RemoteError("Remote-control channel is not connected.")
        self._sock.sendall(encode_frame(key_command(key).encode()))

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.sendall(encode_frame(b"", opcode=0x8))
                self._sock.close()
            except OSError:
                pass
        self._sock = None

    def __enter__(self) -> RemoteControl:
        return self

    def __exit__(self, *exc) -> None:
        self.close()
