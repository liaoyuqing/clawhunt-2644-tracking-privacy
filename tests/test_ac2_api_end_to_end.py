"""End-to-end: the HTTP API, the SDK and the deletion background task.

The batch uploaded through POST /api/v1/track/events carries the raw values of
the four sensitive formats; the database must hold the placeholders instead.
Then the member asks for account deletion, the background task runs, and the
raw events must no longer reference the contact while staying in the
anonymous roll-up.
"""

from __future__ import annotations

import json
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from server.api import create_app
from server.models import TrackEventRaw, TrackIdentityLink, TrackOpLog
from trackingsdk.filtering import BANK_CARD_MASK, EMAIL_MASK, ID_CARD_MASK, MASK_TOKEN
from trackingsdk.sdk import TrackSdk

from conftest import ORG_ID

PHONE = "13900001111"
ID_CARD = "11010519491231002X"
EMAIL = "sample.user@example.com"
BANK_CARD = "6222020000000000000"


@pytest.fixture()
def client(session_factory) -> TestClient:
    return TestClient(create_app(session_factory, ORG_ID))


def _event(event: str, props: dict, anon: str = "anon-e2e-1", contact: str | None = None) -> dict:
    return {
        "event_id": str(uuid.uuid4()),
        "event": event,
        "contact_id": contact,
        "anon_track_id": anon,
        "occurred_at": int(time.time() * 1000),
        "props": props,
    }


def _post_batch(client: TestClient, events: list[dict]):
    return client.post("/api/v1/track/events", json={"events": events})


def test_uploaded_event_never_reaches_the_database_in_clear(client: TestClient, session_factory) -> None:
    payload = {
        "note": "call " + PHONE,
        "reach": EMAIL,
        "payee": BANK_CARD,
        "profile_no": ID_CARD,
        "path": "/resource/list",
    }
    response = _post_batch(client, [_event("intent_submit", payload)])
    assert response.status_code == 202, response.text
    assert response.json()["accepted"] == 1

    db = session_factory()
    try:
        row = db.scalars(select(TrackEventRaw)).one()
        stored = json.dumps(row.props, ensure_ascii=False)
        for raw in (PHONE, ID_CARD, EMAIL, BANK_CARD):
            assert raw not in stored
        assert MASK_TOKEN in stored
        assert ID_CARD_MASK in stored
        assert EMAIL_MASK in stored
        assert BANK_CARD_MASK in stored
        assert row.props["path"] == "/resource/list"
    finally:
        db.close()


def test_sdk_batch_then_deletion_leaves_no_contact_reference(client: TestClient, session_factory) -> None:
    contact = uuid.uuid4()

    class ApiTransport:
        def send(self, events: list[dict]) -> None:
            response = _post_batch(client, events)
            assert response.status_code == 202, response.text

    sdk = TrackSdk(ApiTransport(), anon_id="anon-e2e-2", contact_id=contact)
    sdk.track("member_login", {"login_type": "wx", "note": EMAIL})
    sdk.track("my_tab_open", {"entry": "avatar"})
    sdk.track("account_logout", {"logout_type": "manual"})
    assert sdk.flush() == 3

    db = session_factory()
    try:
        before = db.scalar(
            select(func.count()).select_from(TrackEventRaw).where(TrackEventRaw.contact_id == contact)
        )
        total = db.scalar(select(func.count()).select_from(TrackEventRaw))
    finally:
        db.close()
    assert before == 2, "only the identity-bound events carry the contact"
    assert total == 3

    links = client.get("/api/v1/member/tracking-links", params={"contact_id": str(contact)})
    assert links.status_code == 200
    assert links.json()["active_links"] == 0

    deletion = client.post(
        "/api/v1/member/account/deletion",
        json={"contact_id": str(contact), "org_id": str(ORG_ID), "reason": "member initiated"},
    )
    assert deletion.status_code == 202, deletion.text
    assert deletion.json()["status"] == "pending"

    db = session_factory()
    try:
        remaining = db.scalar(
            select(func.count()).select_from(TrackEventRaw).where(TrackEventRaw.contact_id == contact)
        )
        live_links = db.scalar(
            select(func.count())
            .select_from(TrackIdentityLink)
            .where(
                TrackIdentityLink.contact_id == contact,
                TrackIdentityLink.deleted_at.is_(None),
            )
        )
        anon_rows = db.scalar(
            select(func.count())
            .select_from(TrackEventRaw)
            .where(TrackEventRaw.anon_track_id == "anon-e2e-2")
        )
        logs = list(db.scalars(select(TrackOpLog).where(TrackOpLog.subject_contact_id == contact)))
        assert remaining == 0
        assert live_links == 0
        # my_tab_open is not identity bound, so its row never carried the contact
        # and survives the purge together with the two identity-bound events.
        assert anon_rows == 3
        anonymised = db.scalar(
            select(func.count())
            .select_from(TrackEventRaw)
            .where(TrackEventRaw.anon_track_id == "anon-e2e-2", TrackEventRaw.contact_id.is_(None))
        )
        assert anonymised == 3
        assert len(logs) == 1
        assert logs[0].action == "track.account_deletion"
        assert logs[0].status == "done"
    finally:
        db.close()


def test_deletion_endpoint_accepts_an_unknown_contact_without_inventing_rows(client: TestClient, session_factory) -> None:
    stranger = str(uuid.uuid4())
    response = client.post(
        "/api/v1/member/account/deletion",
        json={"contact_id": stranger, "org_id": str(ORG_ID)},
    )
    assert response.status_code == 202
    db = session_factory()
    try:
        assert db.scalar(select(func.count()).select_from(TrackOpLog)) == 0
        assert db.scalar(select(func.count()).select_from(TrackEventRaw)) == 0
    finally:
        db.close()


def test_undeclared_event_is_rejected(client: TestClient) -> None:
    response = _post_batch(client, [_event("not_an_event", {})])
    assert response.status_code == 400
    assert "undeclared tracking event" in response.json()["detail"]


def test_empty_batch_is_rejected(client: TestClient) -> None:
    response = _post_batch(client, [])
    assert response.status_code == 422


def test_healthz(client: TestClient) -> None:
    assert client.get("/healthz").json() == {"status": "ok"}
