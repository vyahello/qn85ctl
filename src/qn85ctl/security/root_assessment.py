"""Root feasibility assessment — read-only, no exploitation.

Interprets capability flags and compares the connected TV against PUBLIC
community reports. It never downloads, installs or runs any root tool, never
touches firmware, and never changes device security.

The evidence list is a dated snapshot of public GitHub reports (community
self-reports, not independently verified). To update it, append Evidence
entries with source URLs; don't remove old ones without a reason.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from qn85ctl.core.capability import ROOT_RELEVANT_KEYS

RESEARCH_DATE = "2026-12-07"

# Samsung model codes: <region 2 letters><size 2 digits><series...><year letter>...
#   QE55QN85BAUXUA → QN85B,   UE43BU8075UXXU → BU8075U,   QA75QN85BAWXXY → QN85B
_MODEL_RE = re.compile(r"^[A-Z]{2}\d{2}([A-Z]{1,3}\d{2,4}[A-Z])")


def model_family(model: str | None) -> str | None:
    if not model:
        return None
    m = _MODEL_RE.match(model.strip().upper())
    return m.group(1) if m else None


def firmware_build(firmware: str | None) -> str | None:
    """'T-PTMDEUC-1722.1' → '1722.1'."""
    if not firmware:
        return None
    m = re.search(r"(\d{4}(?:\.\d+)?)\s*$", firmware.strip())
    return m.group(1) if m else None


@dataclass(frozen=True, slots=True)
class Evidence:
    source: str
    url: str
    date: str
    claim: str
    root_worked: bool | None  # None = not a device report
    families: tuple[str, ...]  # model families the report concerns (empty = general)
    builds: tuple[str, ...]  # firmware builds the report concerns (prefix match)
    quality: str

    def relevance(self, family: str | None, build: str | None) -> str:
        if not self.families and not self.builds:
            return "general"
        fam = bool(family and family in self.families)
        bld = bool(build and any(build.startswith(b) for b in self.builds))
        if fam and bld:
            return "MATCHES this model and firmware"
        if fam:
            return "same model family, different firmware"
        if bld:
            return "same firmware branch, different model"
        return "different model and firmware"

    def to_dict(self, family: str | None = None, build: str | None = None) -> dict:
        d = asdict(self)
        d["applies_to_this_tv"] = self.relevance(family, build)
        return d


EVIDENCE: list[Evidence] = [
    Evidence(
        "Vetro issue #411 — root stuck on 1722.1 (QN85B)",
        "https://github.com/andrearicci93/vetro/issues/411", f"seen {RESEARCH_DATE}",
        "A QN85B (QA55QN85BAUXEG) on firmware 1722.1 with Vetro 0.7.4 reports root NOT connected; "
        "all root features unavailable.",
        False, ("QN85B",), ("1722.1",), "community report (single user) — medium",
    ),
    Evidence(
        "Vetro issue #70 — QN85B (QA75QN85BAWXXY) log report",
        "https://github.com/andrearicci93/vetro/issues/70", f"seen {RESEARCH_DATE}",
        "Root and launcher reported working on QN85B with firmware T-PTMUABC-1720.7 (Vetro 0.3.2).",
        True, ("QN85B",), ("1720",), "community report — medium",
    ),
    Evidence(
        "Vetro issue #223 — Samsung patched SVE-2025-50109 for Tizen 6.5/7/8",
        "https://github.com/andrearicci93/vetro/issues/223", f"seen {RESEARCH_DATE}",
        "Issue title states Samsung patched SVE-2025-50109 for older Tizen 6.5/7/8 models. Related community "
        "reports (exact issue not pinned down) say 1722.0 blocked root on a 2022 UE43BU8075U and that "
        "maintainers advise assuming root is unavailable on 1722.x.",
        False, ("BU8075U",), ("1722",), "community + maintainer statements — medium; re-read the issue",
    ),
    Evidence(
        "Vetro project README", "https://github.com/andrearicci93/vetro", f"seen {RESEARCH_DATE}",
        "Launcher/debloater/remapper; root-dependent features need a firmware where the route still works.",
        None, (), (), "project documentation — medium",
    ),
    Evidence(
        "chris-ritsen/samsung-tv-root (and forks)", "https://github.com/chris-ritsen/samsung-tv-root",
        f"seen {RESEARCH_DATE}",
        "Independent research reporting root on a QN90B (2022, Tizen 6.5) and a 2026 model; author-owned "
        "devices, self-reported; firmware compatibility with other models is not established.",
        True, ("QN90B",), (), "single-author research, unverified — low",
    ),
]


def assess(caps: dict[str, str], firmware: str | None, model: str | None = None) -> dict:
    flags = {k: caps.get(k, "?") for k in ROOT_RELEVANT_KEYS}
    blockers = []
    if caps.get("sdbd_rootperm") != "enabled":
        blockers.append("sdbd_rootperm=disabled — SDB runs without root")
    if caps.get("rootonoff_support") != "enabled":
        blockers.append("rootonoff_support=disabled — `sdb root on` is not available")
    if caps.get("intershell_support") != "enabled":
        blockers.append("intershell_support=disabled — no interactive shell foothold")
    if caps.get("appcmd_support") != "enabled":
        blockers.append("appcmd_support=disabled — limited app command surface")

    family, build = model_family(model), firmware_build(firmware)
    evidence = [e.to_dict(family, build) for e in EVIDENCE]
    exact = [e for e in EVIDENCE if e.relevance(family, build).startswith("MATCHES")]
    branch_blocked = any(e.root_worked is False and build and any(build.startswith(b) for b in e.builds) for e in EVIDENCE)

    if caps.get("sdbd_rootperm") == "enabled":
        verdict = "sdbd advertises root permission — verify manually before relying on it."
    elif exact and all(e.root_worked is False for e in exact):
        verdict = (f"NOT FEASIBLE. Retail SDB has no root, and public reports for {family} on firmware {build} "
                   "say the known community root route does not work. No safe, verified method is known.")
    elif branch_blocked:
        verdict = (f"NOT FEASIBLE with retail SDB. Public reports indicate the community root route is patched on "
                   f"the {build} firmware branch. No report matches this exact model.")
    elif build is None:
        verdict = ("NOT FEASIBLE with retail SDB. Firmware unknown — record it with `qn85ctl config set firmware "
                   "<version>` to compare against public reports.")
    else:
        verdict = ("NOT FEASIBLE with retail SDB. No public report matches this model/firmware; treat any root "
                   "claim as unverified.")
    return {
        "access_level": "RETAIL / NON-ROOT (Level 1)" if caps.get("sdbd_rootperm") != "enabled" else "ROOT ADVERTISED",
        "capability_flags": flags,
        "blockers": blockers,
        "model": model or "unknown",
        "model_family": family or "unknown",
        "firmware": firmware or "unknown",
        "firmware_build": build or "unknown",
        "verdict": verdict,
        "evidence": evidence,
        "policy": [
            "qn85ctl never runs an exploit, installs a root package (e.g. Vetro), downgrades firmware, "
            "or modifies boot/recovery/system partitions.",
            "Firmware downgrades are not possible on retail Samsung TVs through supported means; don't attempt them.",
            "Any root method must be reviewed manually and authorized explicitly, outside this tool.",
        ],
        "research_date": RESEARCH_DATE,
    }
