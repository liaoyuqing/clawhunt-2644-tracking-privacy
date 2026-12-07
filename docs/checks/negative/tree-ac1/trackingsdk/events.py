"""The fixed catalogue of tracking events (13 total).

The catalogue is the single source of truth shared by the SDK, the collection
inventory document (docs/tracking-collection-inventory.md) and the tests that
assert the document lists all 13 events with purpose and retention.
"""

from __future__ import annotations

import dataclasses


@dataclasses.dataclass(frozen=True)
class TrackEvent:
    """Static metadata of one tracking event."""

    code: str
    display_name: str
    client_event: str
    identity_bound: bool
    retention_days: int
    purpose: str


TRACK_EVENTS: tuple[TrackEvent, ...] = (
    TrackEvent("page_view", "page view", "page_view", False, 90, "navigation funnel"),
    TrackEvent("member_login", "member login", "member_login", True, 180, "login audit"),
    TrackEvent("resource_search", "resource search", "resource_search", False, 180, "search demand"),
    TrackEvent("resource_detail_view", "resource detail view", "resource_detail_view", False, 180,
               "resource interest"),
    TrackEvent("resource_favourite", "favourite a resource", "resource_favourite", True, 365,
               "favourite list sync"),
    TrackEvent("intent_submit", "submit intent", "intent_submit", True, 1095, "deal follow-up"),
    TrackEvent("contact_request", "request contact", "contact_request", True, 730, "intro matching"),
    TrackEvent("message_send", "send message", "message_send", True, 365, "conversation delivery"),
    TrackEvent("event_registration", "event registration", "event_registration", True, 730,
               "activity sign-up"),
    TrackEvent("checkin_scan", "venue check-in", "checkin_scan", True, 365, "venue operations"),
    TrackEvent("profile_update", "profile update", "profile_update", True, 730, "data quality"),
    TrackEvent("my_tab_open", "open My tab", "my_tab_open", False, 90, "account settings entry"),
    TrackEvent("account_logout", "log out", "account_logout", True, 180, "session audit"),
)

EVENT_BY_CODE: dict[str, TrackEvent] = {e.code: e for e in TRACK_EVENTS}


def require_known_event(code: str) -> TrackEvent:
    """Return the catalogue entry or raise for an undeclared event name."""
    try:
        return EVENT_BY_CODE[code]
    except KeyError as exc:
        raise ValueError(f"undeclared tracking event: {code!r}") from exc
