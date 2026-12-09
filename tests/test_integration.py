"""Read-only integration tests against a real TV.

Run only when explicitly selected:
    QN85CTL_INTEGRATION_SERIAL=192.168.1.103:26101 pytest -m integration
Never performs destructive operations; does not launch apps.
"""

import os

import pytest

from qn85ctl.core.capability import parse_capabilities
from qn85ctl.core.sdb_client import SdbClient, locate_sdb
from qn85ctl.inventory.applications import parse_vd_applist
from qn85ctl.inventory.packages import parse_applist

SERIAL = os.environ.get("QN85CTL_INTEGRATION_SERIAL")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not SERIAL, reason="set QN85CTL_INTEGRATION_SERIAL")]

READ_ONLY = {"capability", "vd_applist", "applist", "get_state"}


@pytest.fixture(scope="module")
def client():
    return SdbClient(locate_sdb(), SERIAL, transcript=False)


def test_capabilities(client):
    caps = parse_capabilities(client.run_checked("capability").stdout)
    assert caps.get("profile_name") == "tv"


def test_inventory(client):
    apps, count = parse_vd_applist(client.run_checked("vd_applist").stdout)
    assert apps and count == len(apps)
    pkgs, _ = parse_applist(client.run_checked("applist").stdout)
    assert len(pkgs) > 100


def test_only_read_only_ops_used():
    from qn85ctl.core.sdb_client import OPERATIONS

    assert not any(OPERATIONS[k].mutating for k in READ_ONLY)
