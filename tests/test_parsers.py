from qn85ctl.discovery.devices import parse_devices
from qn85ctl.inventory.applications import parse_vd_applist, parse_wascmd_ms
from qn85ctl.inventory.packages import parse_applist
from qn85ctl.management.app_launcher import parse_launch_output

MEGOGO_LAUNCH = """launch app BEd6UQZYva.mggtizen
app_id[3201505002589] launch start
app_id[3201505002589] resumed
spend time for wascmd is [34]ms
"""


def test_vd_applist_real_output(fixture_text):
    apps, count = parse_vd_applist(fixture_text("vd_applist.txt"))
    assert count == 6 and len(apps) == 6
    by = {a.tizen_id: a for a in apps}
    m = by["BEd6UQZYva.mggtizen"]
    assert m.app_id == "3201505002589" and m.package_id == "BEd6UQZYva"
    assert m.title.startswith("MEGOGO") and m.run_title == "MEGOGO"
    assert m.version == "5.4.15" and m.size_bytes == 12775424 and m.use_count == 804
    assert m.is_removable and m.is_multitasking and not m.is_hidden
    assert m.installed_path == "/opt/usr/home/owner/apps_rw/BEd6UQZYva/"
    assert m.install_date == "2023-05-01 16:42:54" or m.install_date.startswith("2023-05-01")
    assert by["g0l3ad0res.emanual"].use_count == 0
    assert by["g0l3ad0res.emanual"].run_title == ""  # empty value parsed
    assert by["org.tizen.netflix-app"].featured == "recommended"


def test_wascmd_time():
    assert parse_wascmd_ms(MEGOGO_LAUNCH) == 34
    assert parse_wascmd_ms("nothing") is None


def test_launch_output():
    assert parse_launch_output(MEGOGO_LAUNCH) == (True, "resumed")
    assert parse_launch_output("") == (False, "unknown")
    assert parse_launch_output("launch start\nlaunch fail") [0] is False


def test_applist_real_output(fixture_text):
    entries, user = parse_applist(fixture_text("applist.txt"))
    assert user == "5001"
    assert len(entries) == 426  # catalog entries, not processes
    ids = {e.app_id for e in entries}
    assert {"org.tizen.netflix-app", "com.samsung.tv.coba.smartthings", "org.tizen.multi-assistant-service"} <= ids


def test_devices_parse(fixture_text):
    devs = parse_devices(fixture_text("devices.txt"))
    assert len(devs) == 1
    d = devs[0]
    assert d.serial == "192.168.1.103:26101" and d.state == "device" and d.name == "QE55QN85BAUXUA"
    assert d.host == "192.168.1.103" and d.port == 26101


def test_devices_parse_ignores_daemon_noise():
    text = "* daemon not running. starting it now on port 26099 *\nList of devices attached \n10.0.0.5:26101\toffline\tTV\n"
    devs = parse_devices(text)
    assert [d.serial for d in devs] == ["10.0.0.5:26101"] and devs[0].state == "offline"
