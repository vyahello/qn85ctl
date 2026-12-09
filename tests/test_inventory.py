import pytest

from qn85ctl.core.exceptions import InvalidAppIdError, UnsupportedOperationError
from qn85ctl.inventory.applications import parse_vd_applist
from qn85ctl.inventory.packages import diff_inventories, parse_applist
from qn85ctl.inventory.services import classify_all, protected_set
from qn85ctl.management.app_launcher import resolve_app
from qn85ctl.management.app_manager import ensure_verified, plan_uninstall
from qn85ctl.management.optimization import audit, recommend

USED = ["Netflix", "YouTube", "MEGOGO", "Browser", "Apple TV"]  # as a user would configure them


@pytest.fixture
def inv(fixture_text):
    return parse_vd_applist(fixture_text("vd_applist.txt"))[0], parse_applist(fixture_text("applist.txt"))[0]


@pytest.fixture
def prot(inv):
    return protected_set(inv[0], USED)


def test_protected_set_resolves_titles_and_ids(inv):
    p = protected_set(inv[0], ["netflix", "BEd6UQZYva", "111299001912", "com.samsung.tv.store"])
    assert {"org.tizen.netflix-app", "BEd6UQZYva.mggtizen", "BEd6UQZYva", "9Ur5IzDKqV.TizenYouTube",
            "com.samsung.tv.store"} <= p
    assert "g0l3ad0res.emanual" not in p


def test_resolve_by_name_and_id(inv):
    apps, pkgs = inv
    assert resolve_app(None, "MEGOGO", apps, pkgs) == ("BEd6UQZYva.mggtizen", apps[3].title)
    assert resolve_app(None, "megogo", apps, pkgs)[0] == "BEd6UQZYva.mggtizen"
    assert resolve_app("3201505002589", None, apps, pkgs)[0] == "BEd6UQZYva.mggtizen"
    assert resolve_app("org.tizen.netflix-app", None, apps, pkgs)[0] == "org.tizen.netflix-app"
    assert resolve_app("com.samsung.tv.coba.smartthings", None, apps, pkgs)[0] == "com.samsung.tv.coba.smartthings"


@pytest.mark.parametrize("bad", ["not.installed.app", "a;reboot", "", "x y"])
def test_resolve_rejects_unknown_or_malformed(inv, bad):
    apps, pkgs = inv
    with pytest.raises(InvalidAppIdError):
        resolve_app(bad, None, apps, pkgs)


def test_resolve_unknown_name(inv):
    with pytest.raises(InvalidAppIdError):
        resolve_app(None, "Disney+", *inv)


def test_owner_apps_and_core_protected(inv, prot):
    _, pkgs = inv
    cls = {c.entry.app_id: c for c in classify_all(pkgs, prot)}
    for app_id in ("org.tizen.netflix-app", "9Ur5IzDKqV.TizenYouTube", "BEd6UQZYva.mggtizen", "org.tizen.browser",
                   "com.samsung.tv.aria-video"):
        assert cls[app_id].protected and cls[app_id].category == "owner-app"
    for core in ("com.samsung.tv.coba.newhome", "org.tizen.chromium-efl", "org.tizen.hdmicec", "hdmicec-service",
                 "org.tizen.tv.swu", "org.tizen.NetworkSetting-Tizen", "org.tizen.smart_security",
                 "com.samsung.tv.coba.setting", "com.samsung.tv.store", "com.samsung.tv.cobalt-yt",
                 "com.samsung.tv.aria-engine", "org.tizen.factory"):
        assert cls[core].protected, core


def test_unknown_packages_default_to_protected(inv):
    _, pkgs = inv
    for c in classify_all(pkgs):
        if c.category == "uncategorized":
            assert c.protected


def test_recommendations_never_target_owner_or_protected(inv, prot):
    apps, pkgs = inv
    recs = recommend(apps, pkgs, prot)
    protected_ids = {c.entry.app_id for c in classify_all(pkgs, prot) if c.protected}
    for r in recs:
        for pid in r.package_ids:
            assert pid not in prot and pid not in protected_ids, (r.component, pid)
        assert r.evidence and r.confidence and r.reversibility and r.risks
        assert "free" not in r.memory_benefit.lower() or "no measurement" in r.memory_benefit.lower()
    # Only e-Manual is a user-app removal suggestion, and it's storage-only.
    user_recs = [r for r in recs if "(user app)" in r.component]
    assert [r.package_ids for r in user_recs] == [["g0l3ad0res"]]


def test_audit_makes_no_changes(inv, prot):
    res = audit(*inv, prot)
    assert res["changes_made"] == 0 and res["package_entries"] == 426
    statuses = {r["title"]: r["status"] for r in res["user_apps"]}
    assert statuses["Netflix"].startswith("In use")


def test_uninstall_plan_refuses_owner_apps(inv, prot, make_client):
    apps, _ = inv
    c, _ = make_client()
    megogo = next(a for a in apps if a.tizen_id == "BEd6UQZYva.mggtizen")
    with pytest.raises(UnsupportedOperationError):
        plan_uninstall(c, megogo, prot)
    emanual = next(a for a in apps if a.package_id == "g0l3ad0res")
    plan = plan_uninstall(c, emanual, prot)
    assert plan.confirm_token == "g0l3ad0res" and "NOT evidence" in plan.consequence


def test_stop_and_uninstall_unverified():
    for key in ("kill", "vd_appuninstall"):
        with pytest.raises(UnsupportedOperationError):
            ensure_verified(key)


def test_inventory_diff():
    old = [{"app_id": "a", "v": 1}, {"app_id": "b", "v": 1}]
    new = [{"app_id": "b", "v": 2}, {"app_id": "c", "v": 1}]
    d = diff_inventories(old, new)
    assert d["added"] == ["c"] and d["removed"] == ["a"] and d["changed"][0]["fields"] == {"v": [1, 2]}
