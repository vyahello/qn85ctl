"""Parse and interpret `sdb capability` output.

Interpretation is deliberately conservative: an *advertised* capability is not
a *verified* one. Where probing the reference device (QN85B, Tizen 6.5) showed different
behaviour from what is advertised, the verdict says so.
"""

from __future__ import annotations

from dataclasses import dataclass


def parse_capabilities(text: str) -> dict[str, str]:
    caps: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        caps[key.strip()] = value.strip()
    return caps


@dataclass(frozen=True, slots=True)
class Feature:
    label: str
    status: str  # AVAILABLE | UNAVAILABLE | ADVERTISED | UNKNOWN
    detail: str


def _flag(caps: dict[str, str], key: str) -> bool | None:
    v = caps.get(key)
    if v is None:
        return None
    return v.lower() in {"enabled", "1", "yes", "true"}


def interpret(caps: dict[str, str]) -> list[Feature]:
    feats: list[Feature] = []

    shell = _flag(caps, "intershell_support")
    feats.append(Feature(
        "Interactive shell",
        "AVAILABLE" if shell else "UNAVAILABLE" if shell is False else "UNKNOWN",
        "intershell_support=" + caps.get("intershell_support", "?")
        + ("; plain `sdb shell <cmd>` returns exit 0 with empty output on retail firmware" if shell is False else ""),
    ))
    root = _flag(caps, "sdbd_rootperm")
    feats.append(Feature("Root through SDB", "AVAILABLE" if root else "UNAVAILABLE" if root is False else "UNKNOWN",
                         "sdbd_rootperm=" + caps.get("sdbd_rootperm", "?")))
    rootonoff = _flag(caps, "rootonoff_support")
    feats.append(Feature("Root on/off switching", "AVAILABLE" if rootonoff else "UNAVAILABLE" if rootonoff is False else "UNKNOWN",
                         "rootonoff_support=" + caps.get("rootonoff_support", "?")))
    feats.append(Feature("Package inventory", "AVAILABLE" if caps else "UNKNOWN",
                         "via `shell 0 vd_applist` / `shell 0 applist` (verified)"))
    can_launch = caps.get("can_launch", "")
    feats.append(Feature("Application launch", "AVAILABLE" if caps else "UNKNOWN",
                         "via `shell 0 was_execute <app>` (verified)" + (f"; can_launch={can_launch}" if can_launch else "")))
    appcmd = _flag(caps, "appcmd_support")
    feats.append(Feature("Generic app commands", "AVAILABLE" if appcmd else "UNAVAILABLE" if appcmd is False else "UNKNOWN",
                         "appcmd_support=" + caps.get("appcmd_support", "?")))
    fs = caps.get("filesync_support", "")
    feats.append(Feature("File transfer", "ADVERTISED" if fs and fs != "disabled" else "UNAVAILABLE",
                         f"filesync_support={fs or '?'}; pull of system/app paths is refused "
                         "('You cannot pull files from this path') on retail firmware"))
    a2p = _flag(caps, "appid2pid_support")
    feats.append(Feature("App-ID → PID mapping", "ADVERTISED" if a2p else "UNAVAILABLE",
                         "appid2pid_support=" + caps.get("appid2pid_support", "?")
                         + ("; `shell 0 appid2pid <app>` returned empty output in testing" if a2p else "")))
    log = _flag(caps, "log_enable")
    feats.append(Feature("System logs", "AVAILABLE" if log else "UNAVAILABLE",
                         "log_enable=" + caps.get("log_enable", "?") + "; Samsung does not support log retrieval on retail TVs"))
    return feats


def access_level_label(caps: dict[str, str]) -> str:
    if _flag(caps, "sdbd_rootperm"):
        return "ROOT (advertised by sdbd — verify before relying on it)"
    return "RETAIL / NON-ROOT"


ROOT_RELEVANT_KEYS = (
    "intershell_support", "sdbd_rootperm", "rootonoff_support", "appcmd_support",
    "platform_version", "product_version", "sdbd_version", "cpu_arch", "platform_build_version",
    "sdbd_plugin_version", "architecture",
)
