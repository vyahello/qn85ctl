"""Parser for `sdb shell 0 applist` — the application/service package catalog.

These are installed entries, NOT running processes.

Observed format:
    \tApplication List for user 5001
    \t'Netflix'\t 'org.tizen.netflix-app'
"""

from __future__ import annotations

import re

from qn85ctl.core.models import PackageEntry

_ENTRY_RE = re.compile(r"^\s*'(?P<name>.*)'\s+'(?P<appid>[^']+)'\s*$")
_USER_RE = re.compile(r"Application List for user (\d+)")


def parse_applist(text: str) -> tuple[list[PackageEntry], str | None]:
    entries = [
        PackageEntry(name=m.group("name"), app_id=m.group("appid"))
        for line in text.splitlines()
        if (m := _ENTRY_RE.match(line))
    ]
    u = _USER_RE.search(text)
    return entries, (u.group(1) if u else None)


def diff_inventories(old: list[dict], new: list[dict], key: str = "app_id") -> dict[str, list]:
    o = {d[key]: d for d in old}
    n = {d[key]: d for d in new}
    changed = []
    for k in o.keys() & n.keys():
        if o[k] != n[k]:
            fields = sorted(f for f in set(o[k]) | set(n[k]) if o[k].get(f) != n[k].get(f) and f != "raw")
            if fields:
                changed.append({"id": k, "fields": {f: [o[k].get(f), n[k].get(f)] for f in fields}})
    return {
        "added": sorted(n.keys() - o.keys()),
        "removed": sorted(o.keys() - n.keys()),
        "changed": sorted(changed, key=lambda c: c["id"]),
    }
