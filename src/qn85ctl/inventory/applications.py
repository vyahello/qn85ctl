"""Parser for `sdb shell 0 vd_applist` (user-facing applications).

Line format observed on a QN85B (Tizen 6.5):
  --------------app_id                                =3201907018807-------------
Records are separated by lines of dashes; the output ends with
  spend time for wascmd is [26]ms
"""

from __future__ import annotations

import re

from qn85ctl.core.models import UserApp

_FIELD_RE = re.compile(r"^-{10,}(?P<key>[^=]+?)\s*=(?P<val>.*?)-{10,}\s*$")
_COUNT_RE = re.compile(r"apps count:\s*(\d+)")
_WASCMD_RE = re.compile(r"spend time for wascmd is \[(\d+)\]ms")


def _int(v: str | None) -> int | None:
    try:
        return int(v) if v not in (None, "") else None
    except ValueError:
        return None


def _bool(v: str | None) -> bool:
    return v == "1"


def parse_vd_applist(text: str) -> tuple[list[UserApp], int | None]:
    """Return (apps, advertised_count). advertised_count lets callers cross-check."""
    records: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in text.splitlines():
        m = _FIELD_RE.match(line.strip())
        if not m:
            continue
        key, val = m.group("key").strip(), m.group("val").strip()
        if key == "app_id":
            current = {}
            records.append(current)
        if current is not None:
            current[key] = val
    apps = [
        UserApp(
            app_id=r.get("app_id", ""),
            tizen_id=r.get("app_tizen_id", ""),
            package_id=r.get("app_package_name", ""),
            title=r.get("app_title", ""),
            run_title=r.get("app_runtitle", ""),
            version=r.get("app_version", ""),
            installed_path=r.get("app_installed_path", ""),
            install_date=r.get("install_date", ""),
            size_bytes=_int(r.get("app_size")),
            use_count=_int(r.get("use_count")),
            is_hidden=_bool(r.get("is_hidden")),
            is_removable=_bool(r.get("is_removable")),
            is_multitasking=_bool(r.get("is_multi_tasking")),
            is_network=_bool(r.get("is_network")),
            is_need_update=_bool(r.get("is_need_update")),
            is_updated=_bool(r.get("is_updated")),
            featured={"1": "myapp", "2": "recommended"}.get(
                r.get("app_featured(1:myapp,2:recommended)", ""), r.get("app_featured(1:myapp,2:recommended)", "")
            ),
            raw=r,
        )
        for r in records
    ]
    m = _COUNT_RE.search(text)
    return apps, (int(m.group(1)) if m else None)


def parse_wascmd_ms(text: str) -> int | None:
    m = _WASCMD_RE.search(text)
    return int(m.group(1)) if m else None


def find_apps(apps: list[UserApp], query: str) -> list[UserApp]:
    q = query.casefold()
    exact = [a for a in apps if q in {a.title.casefold(), a.run_title.casefold(), a.tizen_id.casefold(), a.app_id, a.package_id.casefold()}]
    if exact:
        return exact
    return [a for a in apps if q in a.title.casefold() or q in a.run_title.casefold() or q in a.tizen_id.casefold()]
