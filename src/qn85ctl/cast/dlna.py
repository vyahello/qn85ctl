"""DLNA/UPnP MediaRenderer client for the TV's built-in renderer (http://<tv>:9197/dmr).

This is the "cast to TV" service phones use. We send AVTransport actions:
SetAVTransportURI (+ DIDL-Lite metadata) and Play, plus Stop and status queries.
The TV then fetches the media itself and shows it full screen in its own player.

Verified on QE55QN85BAUXUA (Tizen 6.5, T-PTMDEUC-1722.1) on 2026-12-09: a JPEG
served from the LAN was fetched by the TV and shown full screen.
"""

from __future__ import annotations

import html
import ipaddress
import mimetypes
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from xml.sax.saxutils import escape

from qn85ctl.core.exceptions import Qn85Error

RENDERER_PORT = 9197
AVT = "urn:schemas-upnp-org:service:AVTransport:1"
DEFAULT_CONTROL = "/upnp/control/AVTransport1"
ALLOWED_MEDIA = ("image/", "video/", "audio/")


class CastError(Qn85Error):
    pass


def _check_tv(host: str) -> None:
    ip = ipaddress.ip_address(host)
    if not ip.is_private or ip.is_loopback:
        raise CastError(f"Refusing to cast to {host}: only TVs on the private LAN are allowed.")


def find_avtransport(host: str, *, opener=urllib.request.urlopen, timeout: float = 4.0) -> str:
    """Return the AVTransport control URL from the renderer's device description (read-only)."""
    _check_tv(host)
    path = DEFAULT_CONTROL
    try:
        with opener(f"http://{host}:{RENDERER_PORT}/dmr", timeout=timeout) as r:
            xml = r.read(256 * 1024).decode("utf-8", "replace")
        for svc in re.findall(r"<service>(.*?)</service>", xml, re.S):
            if AVT in svc and (m := re.search(r"<controlURL>\s*([^<\s]+)\s*</controlURL>", svc)):
                path = m.group(1)
                break
        else:
            raise CastError("The TV's media renderer doesn't offer AVTransport.")
    except (urllib.error.URLError, OSError) as e:
        raise CastError(_unreachable_message(host, e)) from e
    if not path.startswith("/"):
        path = "/" + path
    return f"http://{host}:{RENDERER_PORT}{path}"


def _unreachable_message(host: str, err: Exception) -> str:
    from qn85ctl.core.config import TV_REST_PORT
    from qn85ctl.core.hostcheck import LOCAL_NETWORK_HINT, is_host_unreachable, tcp_probe

    inner = getattr(err, "reason", err)
    if isinstance(inner, BaseException) and is_host_unreachable(inner):
        return LOCAL_NETWORK_HINT
    if tcp_probe(host, TV_REST_PORT, timeout=2.0) is not None:
        return (f"The TV at {host} isn't answering on any port — it appears to be off, in deep standby or "
                "offline, or its IP address changed. Turn it on, wait ~30 s, then run `qn85ctl connect --scan` "
                "(finds it and saves the new address).")
    return f"The TV is on, but its media renderer (:{RENDERER_PORT}) isn't answering: {err}"


def didl_metadata(url: str, mime: str, title: str = "qn85ctl") -> str:
    cls = ("object.item.imageItem.photo" if mime.startswith("image/")
           else "object.item.audioItem.musicTrack" if mime.startswith("audio/") else "object.item.videoItem")
    return ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
            '<item id="0" parentID="-1" restricted="1">'
            f"<dc:title>{escape(title)}</dc:title><upnp:class>{cls}</upnp:class>"
            f'<res protocolInfo="http-get:*:{escape(mime)}:*">{escape(url)}</res></item></DIDL-Lite>')


def soap_envelope(action: str, args: list[tuple[str, str]]) -> bytes:
    body = "".join(f"<{k}>{escape(v)}</{k}>" for k, v in args)
    return ('<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{AVT}">{body}</u:{action}></s:Body></s:Envelope>').encode()


def soap_call(control_url: str, action: str, args: list[tuple[str, str]], *,
              opener=urllib.request.urlopen, timeout: float = 8.0) -> str:
    # control_url is built by find_avtransport() from a private-IP literal and http:// only
    req = urllib.request.Request(control_url, data=soap_envelope(action, args), method="POST", headers={  # noqa: S310
        "Content-Type": 'text/xml; charset="utf-8"', "SOAPACTION": f'"{AVT}#{action}"'})
    try:
        with opener(req, timeout=timeout) as r:
            return r.read(256 * 1024).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        text = e.read(4096).decode("utf-8", "replace")
        desc = re.search(r"<errorDescription>(.*?)</errorDescription>", text)
        code = re.search(r"<errorCode>(.*?)</errorCode>", text)
        raise CastError(f"TV refused {action}: HTTP {e.code}"
                        + (f", UPnP {code.group(1)} {desc.group(1) if desc else ''}" if code else "")) from e
    except (urllib.error.URLError, OSError) as e:
        raise CastError(f"{action} failed: {e}") from e


def _tag(xml: str, name: str) -> str | None:
    m = re.search(rf"<{name}>(.*?)</{name}>", xml, re.S)
    return html.unescape(m.group(1)) if m else None


@dataclass(slots=True)
class TransportStatus:
    state: str | None  # PLAYING | STOPPED | PAUSED_PLAYBACK | TRANSITIONING | NO_MEDIA_PRESENT
    status: str | None
    current_uri: str | None


def play(host: str, url: str, mime: str, title: str = "qn85ctl", *, opener=urllib.request.urlopen) -> None:
    ctrl = find_avtransport(host, opener=opener)
    # A photo still on screen keeps the player busy: Play then fails with UPnP 701 "Transition not available"
    # (seen on the QN85B). Stop first; an error here just means nothing was playing.
    try:
        soap_call(ctrl, "Stop", [("InstanceID", "0")], opener=opener)
    except CastError:
        pass
    soap_call(ctrl, "SetAVTransportURI", [("InstanceID", "0"), ("CurrentURI", url),
                                          ("CurrentURIMetaData", didl_metadata(url, mime, title))], opener=opener)
    try:
        soap_call(ctrl, "Play", [("InstanceID", "0"), ("Speed", "1")], opener=opener)
    except CastError as e:
        if "UPnP 701" not in str(e):
            raise
        # The TV may already be starting the new item on its own; accept that, otherwise re-raise.
        ti = soap_call(ctrl, "GetTransportInfo", [("InstanceID", "0")], opener=opener)
        if _tag(ti, "CurrentTransportState") not in {"TRANSITIONING", "PLAYING"}:
            raise


def stop(host: str, *, opener=urllib.request.urlopen) -> None:
    soap_call(find_avtransport(host, opener=opener), "Stop", [("InstanceID", "0")], opener=opener)


def status(host: str, *, opener=urllib.request.urlopen) -> TransportStatus:
    ctrl = find_avtransport(host, opener=opener)
    ti = soap_call(ctrl, "GetTransportInfo", [("InstanceID", "0")], opener=opener)
    mi = soap_call(ctrl, "GetMediaInfo", [("InstanceID", "0")], opener=opener)
    return TransportStatus(_tag(ti, "CurrentTransportState"), _tag(ti, "CurrentTransportStatus"), _tag(mi, "CurrentURI"))


# --------------------------------------------------------------------------- media type
def check_mime(mime: str | None, what: str) -> str:
    mime = (mime or "").split(";")[0].strip().lower()
    if not mime.startswith(ALLOWED_MEDIA):
        raise CastError(f"{what}: type {mime or 'unknown'!r} is not an image, video or audio file. "
                        "Pass --mime (e.g. image/jpeg) if you know better.")
    return mime


def guess_file_mime(name: str) -> str | None:
    return mimetypes.guess_type(name)[0]


def check_url(url: str) -> str:
    u = urllib.parse.urlsplit(url)
    if u.scheme not in {"http", "https"} or not u.netloc:
        raise CastError(f"Not an http(s) URL: {url!r}")
    return url


def probe_url_mime(url: str, *, opener=urllib.request.urlopen, timeout: float = 8.0) -> str | None:
    """Ask the server what the URL is (HEAD, then a 1-byte GET). Falls back to the file extension."""
    check_url(url)
    for method, headers in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
        req = urllib.request.Request(url, method=method, headers={"User-Agent": "qn85ctl", **headers})  # noqa: S310 — check_url: http(s) only
        try:
            with opener(req, timeout=timeout) as r:
                ctype = r.headers.get("Content-Type")
                if ctype:
                    return ctype.split(";")[0].strip()
        except (urllib.error.URLError, OSError, ValueError):
            continue
    return mimetypes.guess_type(urllib.parse.urlsplit(url).path)[0]


def wait_result(host: str, seconds: float = 20.0, *, opener=urllib.request.urlopen, sleep=None, clock=None) -> str:
    """After play(): wait while the TV is TRANSITIONING, then classify.

    Returns 'error' (Status=ERROR_OCCURRED), 'playing' (PLAYING), or 'unknown' (anything else, e.g. a shown
    photo, or still transitioning at the deadline). On the QN85B a failed https image load stays
    TRANSITIONING for ~6-8 s before reporting STOPPED + ERROR_OCCURRED.
    """
    import time

    sleep, clock = sleep or time.sleep, clock or time.monotonic
    end = clock() + seconds
    sleep(1.0)  # give the TV a moment to start
    while clock() < end:
        try:
            s = status(host, opener=opener)
        except CastError:
            return "unknown"
        if (s.status or "").upper() == "ERROR_OCCURRED":
            return "error"
        if s.state == "PLAYING":
            return "playing"
        if s.state not in {"TRANSITIONING", None}:
            return "unknown"
        sleep(0.7)
    return "unknown"


RELAY_MAX_BYTES = 50 * 2**20


def download(url: str, dest_dir, mime: str, *, opener=urllib.request.urlopen, max_bytes: int = RELAY_MAX_BYTES):
    """Fetch an http(s) URL into dest_dir (for relaying to the TV). Refuses non-media and oversized responses."""
    from pathlib import Path

    check_url(url)
    ext = mimetypes.guess_extension(mime) or ""
    dest = Path(dest_dir) / f"media{ext}"
    req = urllib.request.Request(url, headers={"User-Agent": "qn85ctl"})  # noqa: S310 — check_url: http(s) only
    try:
        with opener(req, timeout=20) as r:
            got = (r.headers.get("Content-Type") or mime).split(";")[0].strip().lower()
            check_mime(got, "URL")
            total = 0
            with open(dest, "wb") as f:
                while chunk := r.read(256 * 1024):
                    total += len(chunk)
                    if total > max_bytes:
                        raise CastError(f"URL is larger than {max_bytes // 2**20} MB; download it and cast the file.")
                    f.write(chunk)
    except (urllib.error.URLError, OSError) as e:
        raise CastError(f"Could not download {url}: {e}") from e
    return dest
