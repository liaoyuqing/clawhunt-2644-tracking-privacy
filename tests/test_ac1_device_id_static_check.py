"""Static check: no device unique identifier API is called by the SDK.

Runs the CI scanner over the package and proves it is not vacuous by
scanning a deliberately offending sample and the live adapter.
"""

from __future__ import annotations

import pathlib

import pytest

from trackingsdk.platform_adapter import (
    DeviceUniqueIdAccessError,
    WeAppPlatformAdapter,
    sanitiseSystemInfo,
)
from trackingsdk.static_scan import scan_source, scan_tree

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_package_has_no_device_identifier_access() -> None:
    findings = scan_tree(ROOT)
    assert findings == [], [f.as_dict() for f in findings]


@pytest.mark.parametrize(
    "sample",
    [
        "def f(wx):\n    return wx.getDeviceId()\n",
        "import idfa\n",
        "from device_info import get_device\n",
        "value = wx.oaid\n",
        "field = \"macAddress\"\n",
    ],
)
def test_scanner_flags_offending_samples(sample: str) -> None:
    assert scan_source(sample, "offending_sample.py") != []


def test_adapter_raises_on_identifier_accessor() -> None:
    adapter = WeAppPlatformAdapter(object())
    with pytest.raises(DeviceUniqueIdAccessError):
        adapter.getDeviceId()
    with pytest.raises(DeviceUniqueIdAccessError):
        adapter.getOAID


def test_system_info_is_sanitised() -> None:
    raw = {
        "brand": "iPhone",
        "deviceId": "fictional-device-value",
        "idfa": "00000000-0000-0000-0000-000000000000",
        "macAddress": "02:00:00:00:00:01",
        "windowWidth": 375,
    }
    clean = sanitiseSystemInfo(raw)
    assert clean == {"brand": "iPhone", "windowWidth": 375}


def test_no_identifier_field_is_stored_in_the_schema() -> None:
    from server.models import Base

    forbidden = {"device_id", "imei", "idfa", "idfv", "oaid", "mac_address"}
    for table in Base.metadata.sorted_tables:
        columns = {c.name for c in table.columns}
        assert columns.isdisjoint(forbidden), table.name


def test_all_business_tables_carry_the_platform_columns() -> None:
    from server.models import Base

    required = {"id", "org_id", "site_id", "created_at", "created_by", "updated_at", "deleted_at"}
    for table in Base.metadata.sorted_tables:
        assert required.issubset({c.name for c in table.columns}), table.name
