"""Evidence-based cleanup audit and optimization planning.

Ground rules:
  * package presence ≠ running process; running state is not verifiable here;
  * removing a package is not a measured RAM gain;
  * system components can only be influenced through the TV's own Settings
    (privacy/ads/voice/ambient toggles) — qn85ctl never disables packages;
  * every recommendation states its evidence and confidence.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass

from qn85ctl.core.models import PackageEntry, UserApp
from qn85ctl.inventory.services import classify_all

RUNNING_UNVERIFIABLE = "unverifiable (no process list on retail SDB)"


@dataclass(slots=True)
class Recommendation:
    component: str
    package_ids: list[str]
    purpose: str
    action: str  # what the user can do — always via official UI or verified commands
    evidence: str
    running: str
    storage_benefit: str
    memory_benefit: str
    performance_benefit: str
    risks: str
    reversibility: str
    confidence: str  # high | medium | low

    def to_dict(self) -> dict:
        return asdict(self)


def audit(user_apps: list[UserApp], packages: list[PackageEntry], protected: set[str] | None = None) -> dict:
    protected = protected or set()
    classified = classify_all(packages, protected)
    cats = Counter(c.category for c in classified)
    protected_count = sum(1 for c in classified if c.protected)
    app_rows = []
    for a in user_apps:
        if a.tizen_id in protected:
            status = "In use (protected in config)"
        elif a.use_count == 0:
            status = "Never opened (use_count=0)"
        else:
            status = f"Used {a.use_count}×"
        app_rows.append({"title": a.title, "tizen_id": a.tizen_id, "use_count": a.use_count,
                         "size_mib": round((a.size_bytes or 0) / 2**20, 1), "removable": a.is_removable,
                         "status": status})
    return {
        "user_apps": app_rows,
        "package_entries": len(packages),
        "categories": dict(sorted(cats.items(), key=lambda kv: -kv[1])),
        "protected_entries": protected_count,
        "classification_provenance": "inferred from package-ID naming",
        "classified": [c.to_dict() for c in classified],
        "changes_made": 0,
    }


def recommend(user_apps: list[UserApp], packages: list[PackageEntry], protected: set[str] | None = None) -> list[Recommendation]:
    protected = protected or set()
    classified = classify_all(packages, protected)
    by_cat: dict[str, list[str]] = {}
    for c in classified:
        by_cat.setdefault(c.category, []).append(c.entry.app_id)
    recs: list[Recommendation] = []

    for a in user_apps:
        if a.tizen_id in protected or a.use_count != 0:
            continue
        recs.append(Recommendation(
            component=f"{a.title} (user app)", package_ids=[a.package_id], purpose="Bundled/pre-installed user app",
            action="Optional: remove via Home > Apps > Settings > select app > Delete. qn85ctl will not delete it.",
            evidence=f"use_count=0 in vd_applist; installed {a.install_date}; is_removable={int(a.is_removable)}",
            running=RUNNING_UNVERIFIABLE,
            storage_benefit=f"≈{(a.size_bytes or 0) / 2**20:.0f} MiB (Samsung-reported app_size)",
            memory_benefit="None expected — an app that is never opened is not resident; no measurement supports a RAM gain",
            performance_benefit="None expected",
            risks="Loses offline documentation; may be reinstalled by firmware updates",
            reversibility="Reinstallable from Samsung Apps / firmware",
            confidence="high (storage only)",
        ))

    settings_recs = [
        ("advertising-analytics", "Viewing-information services (ACR) and interest-based ads",
         "Settings > Support > Terms & Privacy (or General > Terms & Privacy): turn off Viewing Information Services, "
         "Interest-Based Advertisements and Improve Smart Hub/voice recognition where offered",
         "Samsung's own privacy controls; reduces background content recognition and ad requests. "
         "Whether these services are running cannot be verified via SDB",
         "Less personalised recommendations; no functional loss for streaming apps or HDMI"),
        ("preview-recommendation", "Smart Hub previews, auto-run and recommendations",
         "Settings > General > Smart Features: turn off Autorun Smart Hub, Autorun Last App, and Auto Play preview "
         "(names vary by firmware)",
         "Previews/recommendation tiles are fetched over the network when Home opens; disabling them via Settings is supported and reversible",
         "Home shows fewer previews; the last app no longer resumes automatically at power-on"),
        ("voice-assistant", "Voice assistants and wake-word engines",
         "Settings > General > Voice: set the voice assistant to one you use (or Bixby with Voice Wake-up OFF); "
         "disable Alexa/Google if not linked",
         "Several wake-word engines are installed (bixby/alexa); always-listening wake-up is the only part plausibly resident",
         "Hands-free voice wake-up stops; push-to-talk on the remote still works"),
        ("ambient-art", "Ambient mode / Art content",
         "Do not enter Ambient mode; disable 'Ambient Mode' auto-start in General > Power and Energy Saving if present",
         "Ambient/Art templates only run when Ambient mode is shown",
         "Ambient mode no longer starts automatically"),
        ("smartthings-iot", "SmartThings / IoT / multi-device",
         "If no SmartThings devices are used: Settings > General > External Device Manager > disable unneeded "
         "'Device Connection Manager' items; leave casting (AirPlay/Screen mirroring) enabled if used",
         "Many components; most are on-demand. No evidence any are resident",
         "SmartThings phone control, automations and auto-detection of new devices may stop; keep HDMI-CEC (Anynet+) ON for PS3/PS5"),
    ]
    for cat, comp, action, why, risk in settings_recs:
        ids = by_cat.get(cat, [])
        if not ids:
            continue
        recs.append(Recommendation(
            component=comp, package_ids=ids[:12] + ([f"…+{len(ids) - 12} more"] if len(ids) > 12 else []),
            purpose=next((c.purpose for c in classified if c.category == cat), ""),
            action=action,
            evidence=f"{len(ids)} matching package entries in applist (inferred by name). {why}",
            running=RUNNING_UNVERIFIABLE,
            storage_benefit="None (settings toggle; packages stay installed)",
            memory_benefit="Unknown — measure available RAM with the companion before/after",
            performance_benefit="Unknown until benchmarked; plausibly small (less Home-screen network/UI work)",
            risks=risk,
            reversibility="Fully reversible in the same Settings menu",
            confidence="low (no runtime evidence available)",
        ))

    recs.append(Recommendation(
        component="Measure before modifying", package_ids=[],
        purpose="Establish a baseline so any change can be judged by data",
        action="1) qn85ctl monitor start + companion app; 2) qn85ctl apps benchmark --name MEGOGO --runs 5 --label baseline "
        "(and youtube/netflix/home); 3) apply ONE settings change; 4) repeat with --label after-<change>; "
        "5) qn85ctl report --compare baseline after-<change>",
        evidence="No retail-SDB measurement links any package to slowness",
        running="n/a", storage_benefit="n/a", memory_benefit="n/a", performance_benefit="Enables real evidence",
        risks="None", reversibility="n/a", confidence="high",
    ))
    recs.append(Recommendation(
        component="Power-cycle hygiene", package_ids=[],
        purpose="Clear accumulated app/runtime state",
        action="Unplug for 30 s (or hold Power on remote until restart) occasionally; Samsung TVs normally use fast standby, not a full power-off",
        evidence="Tizen TVs suspend rather than reboot on Power; long uptimes can accumulate background app state. "
        "Verify with cold-start + launch benchmarks before/after",
        running="n/a", storage_benefit="None", memory_benefit="Measure with companion before/after",
        performance_benefit="Measure", risks="None", reversibility="n/a", confidence="medium",
    ))
    return recs
