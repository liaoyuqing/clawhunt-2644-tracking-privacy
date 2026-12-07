"""Acceptance criterion 1: four sensitive formats masked before upload.

Fictional values only; every number below is syntactically valid but belongs
to nobody (样例号码/000 开头卡号/example.com 邮箱).
"""

from __future__ import annotations

import json

import pytest

from trackingsdk.filtering import (
    BANK_CARD_MASK,
    EMAIL_MASK,
    ID_CARD_MASK,
    MASK_TOKEN,
    REDACTED_TOKEN,
    SensitiveValueFilter,
)
from trackingsdk.sdk import TrackSdk
from trackingsdk.transport import HttpTransport, UploadEndpoint

PHONE = "13900001111"
ID_CARD = "11010519491231002X"
EMAIL = "sample.user@example.com"
BANK_CARD = "6222020000000000000"
BANK_CARD_GROUPED = "6222 0200 0000 0000 000"
CLEAN_TEXT = "resource/profile?tab=fav"


class RecordingTransport:
    """Transport double that records exactly what reached the network layer."""

    def __init__(self) -> None:
        self.batches: list[list[dict]] = []

    def send(self, events: list[dict]) -> None:
        self.batches.append(events)


def build_sdk() -> tuple[TrackSdk, RecordingTransport]:
    transport = RecordingTransport()
    return TrackSdk(transport), transport


@pytest.mark.parametrize(
    "label,raw,expected",
    [
        ("phone", PHONE, MASK_TOKEN),
        ("id_card", ID_CARD, ID_CARD_MASK),
        ("email", EMAIL, EMAIL_MASK),
        ("bank_card", BANK_CARD, BANK_CARD_MASK),
        ("bank_card_grouped", BANK_CARD_GROUPED, BANK_CARD_MASK),
        ("phone_in_text", "联系 " + PHONE + " 即可", MASK_TOKEN),
        ("email_in_text", "mailto " + EMAIL, EMAIL_MASK),
        ("id_card_lowercase_x", ID_CARD.lower(), ID_CARD_MASK),
    ],
)
def test_each_format_is_replaced_before_upload(label: str, raw: str, expected: str) -> None:
    sdk, transport = build_sdk()
    sdk.track("intent_submit", {"note": raw, "label": label})
    sdk.flush()
    assert len(transport.batches) == 1
    props = transport.batches[0][0]["props"]
    assert props["note"] == expected
    assert props["label"] == "phone" or props["label"] == label
    raw_payload = json.dumps(transport.batches[0], ensure_ascii=False)
    assert raw.replace(" ", "") not in raw_payload.replace(" ", "")


def test_clean_values_are_not_touched() -> None:
    sdk, transport = build_sdk()
    sdk.track("page_view", {"path": CLEAN_TEXT, "duration_ms": 1200, "flag": True})
    sdk.flush()
    props = transport.batches[0][0]["props"]
    assert props == {"path": CLEAN_TEXT, "duration_ms": 1200, "flag": True}


def test_nested_structures_and_lists_are_filtered() -> None:
    sdk, transport = build_sdk()
    sdk.track(
        "contact_request",
        {
            "target": {"owner": {"mail": EMAIL}},
        },
    )
    sdk.flush()
    assert transport.batches[0][0]["props"]["target"]["owner"]["mail"] == EMAIL_MASK
    sdk.track("message_send", {"answers": [PHONE, ID_CARD, CLEAN_TEXT]})
    sdk.flush()
    assert transport.batches[1][0]["props"]["answers"] == [
        MASK_TOKEN,
        ID_CARD_MASK,
        CLEAN_TEXT,
    ]


def test_blocked_keys_are_dropped_and_never_sent() -> None:
    sdk, transport = build_sdk()
    sdk.track(
        "member_login",
        {"phone": PHONE, "email": EMAIL, "device_id": "abc", "login_type": "wx"},
    )
    sdk.flush()
    props = transport.batches[0][0]["props"]
    assert props == {"login_type": "wx"}


def test_combined_value_becomes_a_single_opaque_token() -> None:
    combined = PHONE + " / " + EMAIL
    masked, hits = SensitiveValueFilter().apply({"note": combined})
    assert masked["note"] in (MASK_TOKEN, EMAIL_MASK)
    assert PHONE not in masked["note"]
    assert EMAIL not in masked["note"]
    assert len(hits) == 1


def test_numeric_phone_is_masked_too() -> None:
    sdk, transport = build_sdk()
    sdk.track("checkin_scan", {"seat": int(PHONE)})
    sdk.flush()
    assert transport.batches[0][0]["props"]["seat"] == MASK_TOKEN


def test_http_transport_payload_contains_no_raw_value() -> None:
    sent: list[dict] = []
    transport = HttpTransport(
        UploadEndpoint(base_url="https://track.example.invalid"),
        request=sent.append,
    )
    sdk = TrackSdk(transport)
    sdk.track(
        "profile_update",
        {"a": PHONE, "b": ID_CARD, "c": EMAIL, "d": BANK_CARD, "keep": CLEAN_TEXT},
    )
    sdk.flush()
    body = sent[0]["data"]
    for raw in (PHONE, ID_CARD, EMAIL, BANK_CARD, BANK_CARD_GROUPED.replace(" ", "")):
        assert raw not in body
    for mask in (MASK_TOKEN, ID_CARD_MASK, EMAIL_MASK, BANK_CARD_MASK):
        assert mask in body
    assert CLEAN_TEXT in body


def test_transport_refuses_unfiltered_payload() -> None:
    transport = HttpTransport(
        UploadEndpoint(base_url="https://track.example.invalid"),
        request=lambda payload: None,
    )
    with pytest.raises(ValueError, match="sensitive value reached the transport"):
        transport.send([{"event": "member_login", "props": {"note": PHONE}}])


def test_oversized_value_is_redacted() -> None:
    masked, hits = SensitiveValueFilter().apply({"blob": "a" * 2500})
    assert masked["blob"] == REDACTED_TOKEN
    assert hits[0].reason == "value_too_long"


def test_filter_does_not_mutate_the_caller_object() -> None:
    original = {"note": PHONE}
    masked, _hits = SensitiveValueFilter().apply(original)
    assert original == {"note": PHONE}
    assert masked == {"note": MASK_TOKEN}
