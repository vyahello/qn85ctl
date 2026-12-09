"""Stop / uninstall — deliberately NOT executable on this TV yet.

Neither `shell 0 kill` nor `shell 0 vd_appuninstall` has been independently
verified on retail firmware, so qn85ctl refuses to run them and
explains why. The `plan_*` functions still produce the exact command,
consequence and rollback so the user can review what *would* happen; once a
human has verified an operation on this TV, flip its Verification in
core/sdb_client.py and the confirmation gate in core/safety.py takes over.
"""

from __future__ import annotations

from qn85ctl.core.exceptions import UnsupportedOperationError
from qn85ctl.core.models import UserApp
from qn85ctl.core.safety import DestructivePlan
from qn85ctl.core.sdb_client import OPERATIONS, SdbClient, Verification


def plan_stop(client: SdbClient, app: UserApp) -> DestructivePlan:
    return DestructivePlan(
        operation="Stop application",
        command=client.build_args("kill", app.package_id),
        target=f"{app.title} ({app.tizen_id})",
        consequence="The app is terminated; unsaved playback position may be lost.",
        rollback="Relaunch with `qn85ctl apps launch " + app.tizen_id + "`.",
        confirm_token=app.tizen_id,
    )


def plan_uninstall(client: SdbClient, app: UserApp, protected: set[str] | None = None) -> DestructivePlan:
    problems = []
    if not app.is_removable:
        problems.append("is_removable=0")
    if app.tizen_id in (protected or set()):
        problems.append("app is protected in your config (`qn85ctl config unprotect` to change)")
    if problems:
        raise UnsupportedOperationError(f"Refusing to plan uninstall of {app.title}: " + ", ".join(problems))
    return DestructivePlan(
        operation="Uninstall user application",
        command=client.build_args("vd_appuninstall", app.package_id),
        target=f"{app.title} ({app.package_id}), {round((app.size_bytes or 0) / 2**20, 1)} MiB",
        consequence="App and its local data are removed. Note is_removable=1 only means Samsung permits removal; "
        "it is NOT evidence that removal is safe or that it frees RAM.",
        rollback="Reinstall from Samsung Apps (Smart Hub > Apps > search). Local app data/sign-in is not restored.",
        confirm_token=app.package_id,
    )


def ensure_verified(op_key: str) -> None:
    op = OPERATIONS[op_key]
    if op.verification is not Verification.VERIFIED:
        raise UnsupportedOperationError(
            f"'{op.description}' (`{' '.join(op.template)}`) is UNVERIFIED on retail Samsung firmware. "
            "qn85ctl will not execute it. Use the TV's own UI (hold the app tile > Remove; or close via "
            "Home > Recent) instead."
        )
