"""Safety policy: redaction of sensitive identifiers and destructive-action gating.

Policy (enforced in code, not just documentation):
  * default mode is read-only;
  * a destructive operation shows the exact command, target and consequence,
    then requires the user to TYPE the exact target identifier;
  * there is deliberately no --force / --yes bypass;
  * bulk removal of system packages is never offered.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from qn85ctl.core.exceptions import SafetyAbortError

REDACTED = "[REDACTED]"

_lock = threading.Lock()
_secrets: set[str] = set()

# Key/value lines that look like identifiers: duid=..., "duid": "...", DUID: ...
_KEYED_PATTERNS = [
    re.compile(r"(?i)(\bduid\b\s*[:=]\s*\"?)([A-Za-z0-9+/=_-]{6,})"),
    re.compile(r"(?i)(\"duid\"\s*:\s*\")([^\"]+)"),
    re.compile(r"(?i)(\b(?:psid|serial[_ ]?number|token)\b\s*[:=]\s*\"?)([A-Za-z0-9+/=_-]{6,})"),
]


def register_secret(value: str) -> None:
    """Remember a sensitive value (e.g. the DUID) so it is redacted everywhere."""
    value = value.strip()
    if len(value) >= 4:
        with _lock:
            _secrets.add(value)


def clear_secrets() -> None:
    with _lock:
        _secrets.clear()


def redact(text: str) -> str:
    if not text:
        return text
    with _lock:
        secrets = sorted(_secrets, key=len, reverse=True)
    for s in secrets:
        text = text.replace(s, REDACTED)
    for pat in _KEYED_PATTERNS:
        text = pat.sub(lambda m: m.group(1) + REDACTED, text)
    return text


@dataclass(slots=True)
class DestructivePlan:
    operation: str
    command: list[str]
    target: str
    consequence: str
    rollback: str
    confirm_token: str  # what the user must type exactly


def confirm_destructive(
    plan: DestructivePlan,
    *,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
) -> None:
    """Show the plan and require the user to type the exact target. Raise on mismatch."""
    print_fn("")
    print_fn("!! POTENTIALLY DESTRUCTIVE OPERATION — review carefully")
    print_fn(f"   Operation:   {plan.operation}")
    print_fn(f"   Command:     {' '.join(plan.command)}")
    print_fn(f"   Target:      {plan.target}")
    print_fn(f"   Consequence: {plan.consequence}")
    print_fn(f"   Rollback:    {plan.rollback}")
    print_fn("")
    try:
        typed = input_fn(f"Type '{plan.confirm_token}' exactly to proceed (anything else aborts): ")
    except (EOFError, KeyboardInterrupt):
        typed = ""
    if typed.strip() != plan.confirm_token:
        raise SafetyAbortError("Confirmation did not match — nothing was changed.")


def reject_bulk(targets: Iterable[str]) -> None:
    """Destructive operations accept exactly one target."""
    targets = list(targets)
    if len(targets) != 1:
        raise SafetyAbortError("Destructive operations accept exactly one target; bulk actions are not supported.")
