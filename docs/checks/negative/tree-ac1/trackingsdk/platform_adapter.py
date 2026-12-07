"""WeChat mini-program platform adapter.

This is the SDK-side counterpart of the mini-program v1 (S3-MINI): the same
interface the SDK calls inside the WeChat runtime, implemented with plain
objects so it can be unit tested without the developer tool.

Device unique identifiers are deliberately NOT exposed.  The adapter has no
method that returns a hardware identifier of any kind,
and the one accessor the WeChat runtime does provide (getSystemInfoSync) is
blocked at runtime: sanitiseSystemInfo() removes every identifier field before
the payload leaves the SDK, and any call to a blocked accessor raises
DeviceUniqueIdAccessError instead of silently returning a value.
"""

from __future__ import annotations

from typing import Any, Mapping

#: Fields that carry a device unique identifier and are always removed.
# scope: device-identifier-deny-list
DEVICE_ID_FIELDS: frozenset[str] = frozenset({
    "deviceId",
    "device_id",
    "uuid",
    "imei",
    "imsi",
    "idfa",
    "idfv",
    "oaid",
    "androidId",
    "android_id",
    "macAddress",
    "mac_address",
    "serialNumber",
    "serial_number",
})

#: Accessor names that would read a device unique identifier.
FORBIDDEN_ACCESSORS: frozenset[str] = frozenset({
    "getDeviceId",
    "getImei",
    "getImsi",
    "getIDFA",
    "getIDFV",
    "getOAID",
    "getAndroidId",
    "getMacAddress",
    "DEVICE_ID",
    "deviceId",
})
# scope: end


class DeviceUniqueIdAccessError(RuntimeError):
    """Raised when SDK code tries to reach a device unique identifier."""


def sanitiseSystemInfo(info: Mapping[str, Any]) -> dict[str, Any]:
    """Drop every device-identifier field from a WeChat system info object."""
    return {k: v for k, v in info.items() if k not in DEVICE_ID_FIELDS}


class WeAppPlatformAdapter:
    """Minimal wx.* facade used by the SDK.

    Only the calls the SDK is allowed to make are implemented: storage for
    the anonymous install id, the network request used by the transport and
    the sanitised system information.  Anything identifier-shaped raises
    DeviceUniqueIdAccessError so a regression fails loudly in tests.
    """

    def __init__(self, wx: Any) -> None:
        self._wx = wx

    def getSystemInfoSync(self) -> dict[str, Any]:  # noqa: N802 (WeChat naming)
        raw = getattr(self._wx, "getSystemInfoSync", None)
        info = raw() if callable(raw) else {}
        return sanitiseSystemInfo(info)

    def setStorageSync(self, key: str, value: Any) -> None:  # noqa: N802
        store = getattr(self._wx, "setStorageSync", None)
        if callable(store):
            store(key, value)

    def getStorageSync(self, key: str) -> Any:  # noqa: N802
        load = getattr(self._wx, "getStorageSync", None)
        return load(key) if callable(load) else ""

    def request(self, options: Mapping[str, Any]) -> Any:
        req = getattr(self._wx, "request", None)
        if not callable(req):
            raise DeviceUniqueIdAccessError("network is unavailable in this runtime")
        return req(dict(options))

    def __getattr__(self, name: str) -> Any:
        if name in FORBIDDEN_ACCESSORS:
            raise DeviceUniqueIdAccessError(f"access to {name} is forbidden by policy")
        raise AttributeError(name)
