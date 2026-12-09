from qn85ctl.core.capability import access_level_label, interpret, parse_capabilities
from qn85ctl.security.root_assessment import assess


def test_parse_real_capabilities(fixture_text):
    caps = parse_capabilities(fixture_text("capability.txt"))
    assert caps["intershell_support"] == "disabled"
    assert caps["sdbd_rootperm"] == "disabled"
    assert caps["rootonoff_support"] == "disabled"
    assert caps["appcmd_support"] == "disabled"
    assert caps["appid2pid_support"] == "enabled"
    assert caps["platform_version"] == "6.5"
    assert caps["cpu_arch"] == "armv7"
    assert caps["sdk_toolpath"] == "/home/owner/share/tmp/sdk_tools"  # value containing '/'
    assert caps["can_launch"] == "tv-samsung"


def test_interpretation_is_conservative(fixture_text):
    feats = {f.label: f.status for f in interpret(parse_capabilities(fixture_text("capability.txt")))}
    assert feats["Interactive shell"] == "UNAVAILABLE"
    assert feats["Root through SDB"] == "UNAVAILABLE"
    assert feats["File transfer"] == "ADVERTISED"  # advertised ≠ verified
    assert feats["App-ID → PID mapping"] == "ADVERTISED"
    assert feats["System logs"] == "UNAVAILABLE"
    assert feats["Application launch"] == "AVAILABLE"


def test_access_level(fixture_text):
    assert access_level_label(parse_capabilities(fixture_text("capability.txt"))) == "RETAIL / NON-ROOT"


def test_root_assessment_recognizes_this_tv(fixture_text):
    res = assess(parse_capabilities(fixture_text("capability.txt")), "T-PTMDEUC-1722.1")
    assert res["verdict"].startswith("NOT FEASIBLE")
    assert len(res["blockers"]) == 4
    assert all(e["url"].startswith("https://") for e in res["evidence"])
    assert any("1722.1" in e["claim"] for e in res["evidence"])
    assert "Level 1" in res["access_level"]
