"""Offline tests for DLNA casting: renderer discovery, SOAP messages, media types, one-file server."""

import io
import urllib.error
import urllib.request

import pytest

from qn85ctl.cast import dlna
from qn85ctl.cast.dlna import CastError
from qn85ctl.cast.server import OneFileServer, parse_range

DMR_XML = b"""<?xml version="1.0"?><root><device><deviceType>urn:schemas-upnp-org:device:MediaRenderer:1</deviceType>
<serviceList>
<service><serviceType>urn:schemas-upnp-org:service:RenderingControl:1</serviceType>
<controlURL>/upnp/control/RenderingControl1</controlURL></service>
<service><serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType>
<controlURL>/upnp/control/AVTransport1</controlURL></service>
</serviceList></device></root>"""


class Resp(io.BytesIO):
    def __init__(self, body=b"", status=200, headers=None):
        super().__init__(body)
        self.status, self.headers = status, headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeRenderer:
    """Records SOAP actions; answers like the QN85B renderer."""

    def __init__(self, state="PLAYING", fail_action=None):
        self.actions, self.bodies, self.state, self.fail_action = [], [], state, fail_action

    def __call__(self, req, timeout):
        url = req if isinstance(req, str) else req.full_url
        if url.endswith("/dmr"):
            return Resp(DMR_XML)
        action = req.headers["Soapaction"].split("#")[1].strip('"')
        self.actions.append(action)
        self.bodies.append(req.data.decode())
        if action == self.fail_action:
            raise urllib.error.HTTPError(url, 500, "err", {}, io.BytesIO(
                b"<s:Envelope><errorCode>714</errorCode><errorDescription>Illegal MIME-type</errorDescription>"
                b"</s:Envelope>"))
        if action == "GetTransportInfo":
            return Resp(f"<CurrentTransportState>{self.state}</CurrentTransportState>"
                        "<CurrentTransportStatus>OK</CurrentTransportStatus>".encode())
        if action == "GetMediaInfo":
            return Resp(b"<CurrentURI>http://192.168.1.2:1234/x/robot.jpeg?a=1&amp;b=2</CurrentURI>")
        return Resp(b"<ok/>")


def test_find_avtransport_from_device_description():
    assert dlna.find_avtransport("192.168.1.50", opener=FakeRenderer()) == \
        "http://192.168.1.50:9197/upnp/control/AVTransport1"


def test_only_private_tvs():
    with pytest.raises(CastError):
        dlna.find_avtransport("8.8.8.8", opener=FakeRenderer())


def test_play_sends_set_uri_with_metadata_then_play():
    r = FakeRenderer()
    dlna.play("192.168.1.50", "http://192.168.1.2:8000/t/robot&1.jpeg", "image/jpeg", "Robot", opener=r)
    assert r.actions == ["Stop", "SetAVTransportURI", "Play"]
    body = r.bodies[1]
    assert "<CurrentURI>http://192.168.1.2:8000/t/robot&amp;1.jpeg</CurrentURI>" in body  # XML-escaped
    assert "object.item.imageItem.photo" in body and "http-get:*:image/jpeg:*" in body  # double-escaped DIDL
    assert "Speed" in r.bodies[2]


def test_upnp_error_is_reported_readably():
    with pytest.raises(CastError, match="UPnP 714 Illegal MIME-type"):
        dlna.play("192.168.1.50", "http://192.168.1.2/x.jpg", "image/jpeg", opener=FakeRenderer(
            fail_action="SetAVTransportURI"))


def test_status_and_stop():
    r = FakeRenderer()
    s = dlna.status("192.168.1.50", opener=r)
    assert s.state == "PLAYING" and s.current_uri.endswith("robot.jpeg?a=1&b=2")  # XML entities decoded
    dlna.stop("192.168.1.50", opener=r)
    assert r.actions[-1] == "Stop"


def test_didl_classes():
    assert "videoItem" in dlna.didl_metadata("u", "video/mp4")
    assert "audioItem" in dlna.didl_metadata("u", "audio/mpeg")


def test_media_type_checks():
    assert dlna.check_mime("image/JPEG; charset=x", "f") == "image/jpeg"
    for bad in (None, "text/html", "application/pdf"):
        with pytest.raises(CastError):
            dlna.check_mime(bad, "f")
    assert dlna.guess_file_mime("robot.jpeg") == "image/jpeg"
    assert dlna.guess_file_mime("clip.mp4") == "video/mp4"


def test_url_checks_and_mime_probe():
    for bad in ("file:///etc/passwd", "ftp://x/y.jpg", "javascript:alert(1)", "robot.jpeg"):
        with pytest.raises(CastError):
            dlna.check_url(bad)
    # gstatic-style URL without an extension: the Content-Type header decides
    def head(req, timeout):
        return Resp(headers={"Content-Type": "image/jpeg"})

    assert dlna.probe_url_mime("https://encrypted-tbn0.gstatic.com/images?q=tbn:x&s=10", opener=head) == "image/jpeg"

    def down(req, timeout):
        raise urllib.error.URLError("offline")

    assert dlna.probe_url_mime("https://example.com/a/clip.mp4", opener=down) == "video/mp4"


# --------------------------------------------------------------------------- one-file server
@pytest.mark.parametrize("header,size,expected", [
    (None, 100, None), ("bytes=0-9", 100, (0, 9)), ("bytes=90-", 100, (90, 99)),
    ("bytes=-10", 100, (90, 99)), ("bytes=0-500", 100, (0, 99)), ("bytes=1-2,5-6", 100, None),
    ("items=0-1", 100, None),
])
def test_parse_range(header, size, expected):
    assert parse_range(header, size) == expected


def test_parse_range_unsatisfiable():
    with pytest.raises(ValueError):
        parse_range("bytes=200-300", 100)


def _get(url, method="GET", headers=None):
    req = urllib.request.Request(url, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), b""


def test_one_file_server_serves_only_that_file_with_ranges(tmp_path):
    f = tmp_path / "robot.jpeg"
    f.write_bytes(bytes(range(256)) * 4)
    (tmp_path / "secret.txt").write_text("do not serve")
    with OneFileServer(f, "127.0.0.1", 0, "image/jpeg", log=lambda m: None) as srv:
        assert srv.token in srv.url and srv.url.endswith("/robot.jpeg")
        code, hdr, body = _get(srv.url)
        assert code == 200 and body == f.read_bytes() and hdr["Content-Type"] == "image/jpeg"
        code, hdr, body = _get(srv.url, headers={"Range": "bytes=10-19"})
        assert code == 206 and body == f.read_bytes()[10:20] and hdr["Content-Range"] == "bytes 10-19/1024"
        assert _get(srv.url, "HEAD")[0] == 200
        base = srv.url.rsplit("/", 2)[0]
        assert _get(base + "/secret.txt")[0] == 404
        assert _get(base + "/" + srv.token + "/../secret.txt")[0] == 404
        assert _get(srv.url.replace(srv.token, "wrongtoken"))[0] == 404
        assert _get(srv.url, headers={"Range": "bytes=5000-6000"})[0] == 416
        assert srv.tv_fetches("127.0.0.1") == 3  # 200, 206, HEAD 200


def test_self_check_passes_and_is_not_counted(tmp_path):
    f = tmp_path / "a.png"
    f.write_bytes(b"x" * 10)
    with OneFileServer(f, "127.0.0.1", 0, "image/png", log=lambda m: None) as srv:
        srv.self_check()
        assert srv.fetches == []


def test_self_check_reports_dropped_connections(tmp_path, monkeypatch):
    f = tmp_path / "a.png"
    f.write_bytes(b"x")

    def dropped(*a, **k):
        raise OSError(57, "Socket is not connected")

    with OneFileServer(f, "127.0.0.1", 0, "image/png", log=lambda m: None) as srv:
        monkeypatch.setattr(urllib.request, "urlopen", dropped)
        with pytest.raises(CastError, match="being dropped"):
            srv.self_check()


def test_server_refuses_directories(tmp_path):
    with pytest.raises(CastError):
        OneFileServer(tmp_path, "127.0.0.1", 0)


def test_unreachable_tv_says_it_looks_off(monkeypatch):
    import qn85ctl.core.hostcheck as hc

    def timeout(req, timeout):
        raise urllib.error.URLError(TimeoutError("timed out"))

    monkeypatch.setattr(hc, "tcp_probe", lambda h, p, timeout=2.0: OSError(60, "timed out"))
    with pytest.raises(CastError, match="appears to be off"):
        dlna.find_avtransport("192.168.1.50", opener=timeout)
    monkeypatch.setattr(hc, "tcp_probe", lambda h, p, timeout=2.0: None)
    with pytest.raises(CastError, match="TV is on, but its media renderer"):
        dlna.find_avtransport("192.168.1.50", opener=timeout)


# --------------------------------------------------------------------------- load result + relay
class StatusRenderer(FakeRenderer):
    def __init__(self, state, status):
        super().__init__(state)
        self.tstatus = status

    def __call__(self, req, timeout):
        url = req if isinstance(req, str) else req.full_url
        if not url.endswith("/dmr") and "GetTransportInfo" in req.headers.get("Soapaction", ""):
            return Resp(f"<CurrentTransportState>{self.state}</CurrentTransportState>"
                        f"<CurrentTransportStatus>{self.tstatus}</CurrentTransportStatus>".encode())
        return super().__call__(req, timeout)


def _wait(r):
    t = [0.0]

    def clock():
        return t[0]

    def sleep(s):
        t[0] += s

    return dlna.wait_result("192.168.1.50", 20, opener=r, sleep=sleep, clock=clock)


def test_wait_result_detects_tv_load_error():
    """QN85B with the gstatic https URL: STOPPED + ERROR_OCCURRED."""
    assert _wait(StatusRenderer("STOPPED", "ERROR_OCCURRED")) == "error"
    assert _wait(StatusRenderer("PLAYING", "OK")) == "playing"
    assert _wait(StatusRenderer("TRANSITIONING", "OK")) == "unknown"  # still transitioning at the deadline
    assert _wait(StatusRenderer("STOPPED", "OK")) == "unknown"


def test_wait_result_waits_out_transitioning_before_error():
    """QN85B: TRANSITIONING for ~6-8 s, then STOPPED + ERROR_OCCURRED."""
    t = [0.0]

    class Late(StatusRenderer):
        def __call__(self, req, timeout):
            self.state, self.tstatus = ("TRANSITIONING", "OK") if t[0] < 8 else ("STOPPED", "ERROR_OCCURRED")
            return super().__call__(req, timeout)

    def sleep(s):
        t[0] += s

    assert dlna.wait_result("192.168.1.50", 20, opener=Late("x", "y"), sleep=sleep, clock=lambda: t[0]) == "error"


def test_download_for_relay(tmp_path):
    def ok(req, timeout):
        return Resp(b"\xff\xd8jpegdata", headers={"Content-Type": "image/jpeg"})

    p = dlna.download("https://example.com/images?q=x", tmp_path, "image/jpeg", opener=ok)
    assert p.read_bytes() == b"\xff\xd8jpegdata" and p.suffix in {".jpg", ".jpeg"}

    def html(req, timeout):
        return Resp(b"<html>", headers={"Content-Type": "text/html"})

    with pytest.raises(CastError):
        dlna.download("https://example.com/x", tmp_path, "image/jpeg", opener=html)

    def big(req, timeout):
        return Resp(b"x" * 2048, headers={"Content-Type": "image/jpeg"})

    with pytest.raises(CastError, match="larger than"):
        dlna.download("https://example.com/x", tmp_path, "image/jpeg", opener=big, max_bytes=1024)
    with pytest.raises(CastError):
        dlna.download("file:///etc/passwd", tmp_path, "image/jpeg", opener=ok)


# --------------------------------------------------------------------------- helper-process fallback
import os  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402

from qn85ctl.cast.server import HELPER_SCRIPT, HelperFileServer, apple_python  # noqa: E402


def test_helper_server_serves_one_file_in_a_separate_process(tmp_path):
    f = tmp_path / "robot.jpeg"
    f.write_bytes(bytes(range(256)) * 4)
    (tmp_path / "other.txt").write_text("no")
    with HelperFileServer(f, "127.0.0.1", 0, "image/jpeg", interpreter=sys.executable) as srv:
        assert srv._proc.pid != os.getpid()
        srv.self_check()
        assert srv.fetches == []  # self-check not counted
        code, hdr, body = _get(srv.url)
        assert code == 200 and body == f.read_bytes() and hdr["Content-Type"] == "image/jpeg"
        code, hdr, body = _get(srv.url, headers={"Range": "bytes=1000-"})
        assert code == 206 and body == f.read_bytes()[1000:]
        base = srv.url.rsplit("/", 2)[0]
        assert _get(base + "/other.txt")[0] == 404
        import time

        time.sleep(0.3)
        assert srv.tv_fetches("127.0.0.1") == 2
    assert srv._proc.poll() is not None  # stopped on exit


def test_helper_refuses_public_bind(tmp_path):
    f = tmp_path / "a.png"
    f.write_bytes(b"x")
    with pytest.raises(CastError, match="didn't start"):
        HelperFileServer(f, "8.8.8.8", 0, "image/png", interpreter=sys.executable, ready_timeout=4).start()


def test_helper_reports_missing_interpreter(tmp_path):
    f = tmp_path / "a.png"
    f.write_bytes(b"x")
    with pytest.raises(CastError, match="Could not start"):
        HelperFileServer(f, "127.0.0.1", 0, interpreter=str(tmp_path / "no-python")).start()


@pytest.mark.skipif(not shutil.which("/usr/bin/python3") or sys.platform != "darwin",
                    reason="needs Apple's /usr/bin/python3")
def test_helper_compiles_on_apple_python(tmp_path):
    if apple_python() is None:
        pytest.skip("Command Line Tools not installed")
    r = subprocess.run(["/usr/bin/python3", "-I", "-c",
                        f"import ast,sys; ast.parse(open({str(HELPER_SCRIPT)!r}).read())"],
                       capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr


def test_apple_python_is_macos_only(monkeypatch):
    monkeypatch.setattr("platform.system", lambda: "Linux")
    assert apple_python() is None


class R701(FakeRenderer):
    """Answers Play with UPnP 701, like the QN85B right after showing a photo."""

    def __call__(self, req, timeout):
        url = req if isinstance(req, str) else req.full_url
        if not url.endswith("/dmr") and req.headers["Soapaction"].endswith('#Play"'):
            self.actions.append("Play")
            raise urllib.error.HTTPError(url, 500, "err", {}, io.BytesIO(
                b"<errorCode>701</errorCode><errorDescription>Transition not available</errorDescription>"))
        return super().__call__(req, timeout)


def test_play_tolerates_701_when_tv_is_already_starting():
    dlna.play("192.168.1.50", "http://192.168.1.2/x.jpg", "image/jpeg", opener=R701(state="TRANSITIONING"))
    with pytest.raises(CastError, match="701"):
        dlna.play("192.168.1.50", "http://192.168.1.2/x.jpg", "image/jpeg", opener=R701(state="STOPPED"))


def test_play_ignores_stop_error_when_nothing_playing():
    dlna.play("192.168.1.50", "http://192.168.1.2/x.jpg", "image/jpeg", opener=FakeRenderer(fail_action="Stop"))
