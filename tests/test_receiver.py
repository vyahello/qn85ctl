import datetime as dt
import json
import threading
import urllib.request

import pytest

from qn85ctl.core.db import Store
from qn85ctl.core.exceptions import MeasurementValidationError, Qn85Error
from qn85ctl.monitor.receiver import _Server, make_handler, resolve_bind_host, validate_payload

NOW = dt.datetime(2026, 12, 7, 20, 0, tzinfo=dt.UTC)
TS = int(NOW.timestamp() * 1000)


def good(**over):
    s = {"ts": TS, "total_memory": 2_700_000_000, "available_memory": 900_000_000, "cpu_load": 0.31, "errors": []}
    s.update(over)
    return {"v": 1, "samples": [s]}


def test_valid_payload():
    out = validate_payload(good(), now=NOW)
    assert out[0]["available_memory"] == 900_000_000 and out[0]["ts"].startswith("2026-12-07T20:00:00")


def test_nulls_allowed_for_unsupported_values():
    out = validate_payload(good(cpu_load=None, errors=["CPU: NotSupportedError"]), now=NOW)
    assert out[0]["cpu_load"] is None


@pytest.mark.parametrize("payload", [
    {"v": 2, "samples": []},
    {"v": 1, "samples": []},
    {"v": 1, "samples": [{"total_memory": 1}]},
    good(duid="ABC123"),
    good(available_memory=3_000_000_000),
    good(cpu_load=1.5),
    good(cpu_load=True),
    good(total_memory=-1),
    good(total_memory="2GB"),
    good(ts=TS + 3 * 86_400_000),
    good(errors=["x" * 500]),
    [1, 2, 3],
    {"v": 1, "samples": [{}] * 501},
])
def test_invalid_payloads(payload):
    with pytest.raises(MeasurementValidationError):
        validate_payload(payload, now=NOW)


def test_bind_host_rejects_public_and_loopback():
    with pytest.raises(Qn85Error):
        resolve_bind_host(None, "8.8.8.8")
    with pytest.raises(Qn85Error):
        resolve_bind_host(None, "127.0.0.1")
    with pytest.raises(Qn85Error):
        resolve_bind_host(None, "0.0.0.0")
    assert resolve_bind_host(None, "192.168.1.50") == "192.168.1.50"


@pytest.fixture
def server(tmp_path):
    db = tmp_path / "r.db"
    Store(db).close()
    httpd = _Server(("127.0.0.1", 0), make_handler("tok123", db, "serial", lambda m: None))
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", db
    httpd.shutdown()


def post(url, body, token="tok123"):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    req = urllib.request.Request(url + "/v1/samples", data=data, method="POST",
                                 headers={"Content-Type": "application/json", "X-QN85-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_receiver_end_to_end(server):
    url, db = server
    now_ms = int(dt.datetime.now(dt.UTC).timestamp() * 1000)
    body = {"v": 1, "samples": [{"ts": now_ms, "total_memory": 2_700_000_000, "available_memory": 900_000_000,
                                 "cpu_load": 0.25, "errors": []}]}
    assert post(url, body, token="wrong") == 401
    assert post(url, b"{not json") == 400
    assert post(url, {"v": 1, "samples": [{"ts": now_ms, "duid": "X"}]}) == 422
    assert post(url, body) == 200
    with Store(db) as s:
        assert s.latest_measurement("mem_available_bytes")["value"] == 900_000_000
        assert s.latest_measurement("cpu_load_ratio")["provenance"] == "measured:tizen-api"


@pytest.mark.parametrize("system", ["Darwin", "Linux", "Windows"])
def test_dropped_connection_logs_one_line_hint(system, monkeypatch):
    import errno

    from qn85ctl.monitor.receiver import GENERIC_FIREWALL_HINT, MACOS_FIREWALL_HINT

    monkeypatch.setattr("platform.system", lambda: system)

    logged = []
    s = _Server(("127.0.0.1", 0), make_handler("t", ":memory:", None, lambda m: None))
    s.log = logged.append
    try:
        raise OSError(errno.ENOTCONN, "Socket is not connected")
    except OSError:
        s.handle_error(None, ("192.168.1.103", 1234))
    s.server_close()
    hint = MACOS_FIREWALL_HINT if system == "Darwin" else GENERIC_FIREWALL_HINT
    assert logged == [f"192.168.1.103: {hint}"]
