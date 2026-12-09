"""Device discovery: parse `sdb devices`, select a target, optional LAN scan.

DHCP may move the TV (it has been seen at different addresses), so nothing is
hardcoded: the current address comes from `sdb devices`, a user-supplied host,
or an opt-in scan of this computer's private /24.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from qn85ctl.core.config import MAC_SDB_SERVER_PORT, TV_SDBD_PORT
from qn85ctl.core.exceptions import DeviceNotFoundError, DeviceSelectionError, Qn85Error
from qn85ctl.core.models import AttachedDevice


def parse_devices(text: str) -> list[AttachedDevice]:
    devices: list[AttachedDevice] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.lower().startswith("list of devices") or s.startswith("*"):
            continue
        parts = s.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        name = " ".join(parts[2:]) if len(parts) > 2 else ""
        devices.append(AttachedDevice(serial=serial, state=state, name=name))
    return devices


def normalize_target(host: str) -> str:
    """Turn 'host' or 'host:port' into 'host:port' with the TV sdbd port.

    Refuses the local sdb server port (26099), which is a common mix-up.
    """
    host = host.strip()
    if host.count(":") == 1:
        h, p = host.split(":")
        port = int(p)
    else:
        h, port = host, TV_SDBD_PORT
    if port == MAC_SDB_SERVER_PORT:
        raise Qn85Error(
            f"Port {MAC_SDB_SERVER_PORT} is the sdb *server* on this Mac, not the TV. "
            f"The TV's sdbd normally listens on {TV_SDBD_PORT}."
        )
    ipaddress.ip_address(h)  # raises ValueError on garbage
    return f"{h}:{port}"


def select_device(
    devices: list[AttachedDevice],
    preferred: str | None,
    *,
    interactive: bool,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
) -> AttachedDevice:
    ready = [d for d in devices if d.state == "device"]
    if not ready:
        raise DeviceNotFoundError(
            "No TV in 'device' state. Ensure Developer Mode is on and run `qn85ctl connect <TV-IP>`."
        )
    if preferred:
        for d in ready:
            if d.serial == preferred:
                return d
        # Selected serial vanished (e.g. DHCP change): fall through to selection.
    if len(ready) == 1:
        return ready[0]
    if not interactive:
        raise DeviceSelectionError(
            "Multiple devices attached: " + ", ".join(d.serial for d in ready) + ". Use `qn85ctl devices --select`."
        )
    for i, d in enumerate(ready, 1):
        print_fn(f"  [{i}] {d.serial}  {d.name}")
    choice = input_fn("Select device number: ").strip()
    if not choice.isdigit() or not 1 <= int(choice) <= len(ready):
        raise DeviceSelectionError("Invalid selection.")
    return ready[int(choice) - 1]


def local_private_ipv4(probe_target: str = "192.168.0.1") -> str | None:
    """Return this computer's LAN IPv4 used to reach probe_target (UDP connect sends no packet)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((probe_target, 9))
            ip = s.getsockname()[0]
    except OSError:
        return None
    return ip if ipaddress.ip_address(ip).is_private else None


def scan_for_sdbd(local_ip: str, port: int = TV_SDBD_PORT, timeout: float = 0.4) -> list[str]:
    """TCP-connect scan of the local private /24 for the TV sdbd port. Opt-in only."""
    addr = ipaddress.ip_address(local_ip)
    if not addr.is_private:
        raise Qn85Error("Refusing to scan a non-private network.")
    net = ipaddress.ip_network(f"{local_ip}/24", strict=False)

    def probe(ip: str) -> str | None:
        try:
            with socket.create_connection((ip, port), timeout=timeout):
                return ip
        except OSError:
            return None

    with ThreadPoolExecutor(max_workers=64) as ex:
        hits = ex.map(probe, [str(h) for h in net.hosts() if str(h) != local_ip])
    return [h for h in hits if h]
