"""Pre-upload sensitive value filtering for tracking event props.

Filtering happens inside SensitiveValueFilter.apply, which is invoked by the
SDK exactly once per upload, before the transport is called.  Four sensitive
formats are replaced by a fixed placeholder:

* mainland mobile phone number  -> [SENSITIVE_PHONE_MASKED]
* resident identity card number -> [SENSITIVE_ID_CARD_MASKED]
* e-mail address                -> [SENSITIVE_EMAIL_MASKED]
* bank card number              -> [SENSITIVE_BANK_CARD_MASKED]

The replacement is all-or-nothing per value: a phone number that also contains
an e-mail address becomes a single opaque placeholder, so no substring of the
original value survives and the masked output can never be re-joined back into
the original by concatenation.

Over-long digit runs (16+ consecutive digits) are a catch-all for identifiers
that no specific rule recognised; they are masked with the bank-card token
because a 16-19 digit run is the shape shared by card numbers and long member
identifiers.
"""

from __future__ import annotations

import dataclasses
import re
from typing import Any, Mapping

MASK_TOKEN: str = "[SENSITIVE_PHONE_MASKED]"
ID_CARD_MASK: str = "[SENSITIVE_ID_CARD_MASKED]"
EMAIL_MASK: str = "[SENSITIVE_EMAIL_MASKED]"
BANK_CARD_MASK: str = "[SENSITIVE_BANK_CARD_MASKED]"

#: Replaces an entire key whose name alone reveals a sensitive value.
REDACTED_TOKEN: str = "[REDACTED_SENSITIVE_FIELD]"

#: Props keys that are never uploaded, whatever their value is.
# scope: device-identifier-deny-list
EVENT_PROP_BLOCKLIST: frozenset[str] = frozenset({
    "phone",
    "mobile",
    "mobile_phone",
    "id_card",
    "id_card_no",
    "id_number",
    "email",
    "bank_card",
    "card_no",
    "bank_card_no",
    "union_id",
    "openid",
    "open_id",
    "device_id",
    "imei",
    "idfa",
    "idfv",
    "oaid",
    "mac_address",
})
# scope: end

MAX_DEPTH: int = 6
MAX_VALUE_LEN: int = 2000

_MOBILE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_ID_CARD = re.compile(
    r"(?<![0-9A-Za-z])[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])"
    r"(?:0[1-9]|[12]\d|3[01])\d{3}[0-9Xx](?![0-9A-Za-z])"
)
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
_BANK_CARD = re.compile(r"(?<!\d)(?:\d[ \-]?){15,18}\d(?!\d)")
_LONG_DIGITS = re.compile(r"(?<!\d)\d{16,}(?!\d)")

#: Ordered (token, pattern) pairs; the first match wins for the whole value.
_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (ID_CARD_MASK, _ID_CARD),
    (EMAIL_MASK, _EMAIL),
    (BANK_CARD_MASK, _BANK_CARD),
    (MASK_TOKEN, _MOBILE),
)


@dataclasses.dataclass(frozen=True)
class MaskHit:
    """One masking outcome, recorded for audit counters (never for the payload)."""

    path: str
    token: str
    reason: str


def detect_sensitive_token(value: str, *, numeric: bool = False) -> str | None:
    """Return the placeholder that replaces *value*, or None when clean.

    ``numeric=True`` means the value arrived as a JSON number, so the
    id-card shape (which needs its trailing check character) cannot apply.
    """
    if not isinstance(value, str) or not value:
        return None
    for token, pattern in _RULES:
        if numeric and token == ID_CARD_MASK:
            continue
        if pattern.search(value):
            return token
    if _LONG_DIGITS.search(value):
        return BANK_CARD_MASK
    return None


def _is_blocked_key(key: str) -> bool:
    return key.strip().lower() in EVENT_PROP_BLOCKLIST


class SensitiveValueFilter:
    """Stateless, recursive masking of event props."""

    def __init__(self, max_depth: int = MAX_DEPTH, max_value_len: int = MAX_VALUE_LEN) -> None:
        self.max_depth = max_depth
        self.max_value_len = max_value_len

    def apply(self, props: Mapping[str, Any]) -> tuple[dict[str, Any], list[MaskHit]]:
        """Return (masked_props, hits) without mutating *props*."""
        hits: list[MaskHit] = []
        masked = self._walk(props, "", 0, hits)
        return masked, hits

    def _walk(self, node: Any, path: str, depth: int, hits: list[MaskHit]) -> Any:
        if depth > self.max_depth:
            hits.append(MaskHit(path or "$", REDACTED_TOKEN, "depth_limit"))
            return REDACTED_TOKEN
        if isinstance(node, Mapping):
            out: dict[str, Any] = {}
            for raw_key, raw_value in node.items():
                key = str(raw_key)
                child_path = f"{path}.{key}" if path else key
                if _is_blocked_key(key):
                    hits.append(MaskHit(child_path, REDACTED_TOKEN, "blocked_key"))
                    out[key] = REDACTED_TOKEN
                    continue
                out[key] = self._walk(raw_value, child_path, depth + 1, hits)
            return out
        if isinstance(node, (list, tuple)):
            return [
                self._walk(item, f"{path}[{i}]", depth + 1, hits)
                for i, item in enumerate(node)
            ]
        if isinstance(node, bool) or node is None:
            return node
        if isinstance(node, (int, float)):
            text = str(node)
            token = detect_sensitive_token(text, numeric=True)
            if token is not None and len(text) >= 11:
                hits.append(MaskHit(path or "$", token, "numeric_value"))
                return token
            return node
        if isinstance(node, str):
            if len(node) > self.max_value_len:
                hits.append(MaskHit(path or "$", REDACTED_TOKEN, "value_too_long"))
                return REDACTED_TOKEN
            token = detect_sensitive_token(node)
            if token is not None:
                hits.append(MaskHit(path or "$", token, "pattern"))
                return token
            return node
        # Unknown object types are dropped rather than serialised blindly.
        hits.append(MaskHit(path or "$", REDACTED_TOKEN, "unsupported_type"))
        return REDACTED_TOKEN


_DEFAULT_FILTER = SensitiveValueFilter()


def filter_event(event: Mapping[str, Any]) -> dict[str, Any]:
    """Mask the props of one event and return a new event dict.

    Everything outside props is copied unchanged; props is replaced by the
    masked copy.  The filter outcome list is returned in the private
    _mask_hits field for local logging and is stripped by the transport.
    """
    masked_props, hits = _DEFAULT_FILTER.apply(dict(event.get("props") or {}))
    result = dict(event)
    result["props"] = masked_props
    result["_mask_hits"] = [dataclasses.asdict(hit) for hit in hits]
    return result
