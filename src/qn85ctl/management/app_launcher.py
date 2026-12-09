"""Application launching via the verified `shell 0 was_execute <tizen-app-id>`.

Measured values are kept apart:
  * dispatch_ms — host-side round trip of the sdb command (host stopwatch);
  * wascmd_ms   — Samsung's own "spend time for wascmd is [N]ms" figure;
neither is the time until the application is visible or usable.
"""

from __future__ import annotations

from dataclasses import dataclass

from qn85ctl.core.exceptions import InvalidAppIdError, SdbCommandError
from qn85ctl.core.models import PackageEntry, UserApp
from qn85ctl.core.sdb_client import APP_ID_RE, SdbClient
from qn85ctl.inventory.applications import find_apps, parse_vd_applist, parse_wascmd_ms
from qn85ctl.inventory.packages import parse_applist


@dataclass(slots=True)
class LaunchOutcome:
    tizen_id: str
    accepted: bool
    dispatch_ms: float
    wascmd_ms: int | None
    state: str  # resumed | launched | unknown
    raw: str


def load_user_apps(client: SdbClient) -> list[UserApp]:
    return parse_vd_applist(client.run_checked("vd_applist").stdout)[0]


def load_packages(client: SdbClient) -> list[PackageEntry]:
    return parse_applist(client.run_checked("applist").stdout)[0]


def resolve_app(
    query: str | None,
    name: str | None,
    user_apps: list[UserApp],
    packages: list[PackageEntry] | None = None,
) -> tuple[str, str]:
    """Return (tizen_app_id, display_title). Validates against the live inventory."""
    if name:
        hits = find_apps(user_apps, name)
        if not hits:
            raise InvalidAppIdError(f"No installed user app matches name {name!r}.")
        if len(hits) > 1:
            raise InvalidAppIdError(f"Name {name!r} is ambiguous: " + ", ".join(f"{a.title} ({a.tizen_id})" for a in hits))
        return hits[0].tizen_id, hits[0].title
    if not query or not APP_ID_RE.match(query):
        raise InvalidAppIdError(f"Malformed application id: {query!r}")
    for a in user_apps:
        if query in (a.tizen_id, a.app_id):
            return a.tizen_id, a.title
    for p in packages or []:
        if query == p.app_id:
            return p.app_id, p.name
    raise InvalidAppIdError(f"{query!r} is not present in the TV's application inventory.")


def parse_launch_output(text: str) -> tuple[bool, str]:
    low = text.lower()
    accepted = "launch start" in low
    state = "resumed" if "resumed" in low else "launched" if "launched" in low else "unknown"
    if "fail" in low or "error" in low:
        accepted = False
    return accepted, state


def launch(client: SdbClient, tizen_id: str) -> LaunchOutcome:
    r = client.run("was_execute", tizen_id)
    if r.timed_out:
        raise SdbCommandError(f"was_execute timed out after {r.duration_ms:.0f} ms", r)
    accepted, state = parse_launch_output(r.stdout)
    return LaunchOutcome(tizen_id, accepted and r.returncode == 0, r.duration_ms, parse_wascmd_ms(r.stdout), state,
                         r.stdout.strip())
