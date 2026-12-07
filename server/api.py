"""FastAPI surface of the tracking module.

Only three routes are exposed:

  POST /api/v1/track/events             - SDK upload; props are filtered again
                                          server side before the row is stored
  POST /api/v1/member/account/deletion  - the delete button in the "My" tab;
                                          returns 202 and runs the purge in a
                                          background task
  GET  /api/v1/member/tracking-links    - stub read for the privacy page

The application object is only created by create_app() so tests can inject a
session factory bound to their own database.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from typing import Any, Mapping

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from trackingsdk.events import require_known_event
from trackingsdk.filtering import SensitiveValueFilter

from .deletion import process_account_deletion, result_as_dict
from .models import TrackEventRaw, TrackIdentityLink

logger = logging.getLogger("tracking.api")
_SERVER_FILTER = SensitiveValueFilter()


class TrackEventIn(BaseModel):
    """One event as the SDK sends it (props are already filtered client side)."""

    event_id: str = Field(min_length=1, max_length=64)
    event: str = Field(min_length=1, max_length=64)
    contact_id: uuid.UUID | None = None
    anon_track_id: str = Field(min_length=1, max_length=64)
    session_id: str | None = Field(default=None, max_length=64)
    occurred_at: int | None = None
    props: dict[str, Any] = Field(default_factory=dict)


class TrackBatchIn(BaseModel):
    """Batch uploaded by TrackSdk.flush()."""

    events: list[TrackEventIn] = Field(min_length=1, max_length=200)


class AccountDeletionIn(BaseModel):
    """Body of the delete request in the "My" tab."""

    contact_id: uuid.UUID
    org_id: uuid.UUID | None = None
    reason: str = Field(default="member initiated", max_length=200)


def _resolve_contact(request: Request, declared: uuid.UUID | None) -> uuid.UUID | None:
    """Prefer the session contact; a client-declared id is the stub fallback.

    S3-MINI integration point: replace this with the real mini-program session
    lookup. Until then the inbound value is trusted only when no session user
    is attached to the request.
    """
    session_contact = getattr(request.state, "contact_id", None)
    if session_contact:
        return uuid.UUID(str(session_contact))
    return declared


def _persist_batch(db: Session, org_id: uuid.UUID, batch: TrackBatchIn, request: Request) -> int:
    """Store one batch after a second server-side filtering pass."""
    saved = 0
    for item in batch.events:
        meta = require_known_event(item.event)
        masked, _hits = _SERVER_FILTER.apply(item.props)
        contact_id = _resolve_contact(request, item.contact_id)
        if contact_id is not None and meta is not None and not meta.identity_bound:
            contact_id = None
        occurred = (
            dt.datetime.fromtimestamp(item.occurred_at / 1000, tz=dt.timezone.utc)
            if item.occurred_at
            else dt.datetime.now(tz=dt.timezone.utc)
        )
        db.add(
            TrackEventRaw(
                id=uuid.uuid4(),
                org_id=org_id,
                site_id=None,
                created_by=contact_id,
                event=item.event,
                contact_id=contact_id,
                anon_track_id=item.anon_track_id,
                session_id=item.session_id,
                occurred_at=occurred,
                props=masked,
            )
        )
        saved += 1
    db.commit()
    return saved


def create_app(session_factory: sessionmaker[Session], org_id: uuid.UUID) -> FastAPI:
    """Build the FastAPI application with an injected session factory."""
    app = FastAPI(title="tracking-module", version="1.0.0")

    @app.post("/api/v1/track/events", status_code=status.HTTP_202_ACCEPTED)
    def upload_events(batch: TrackBatchIn, request: Request) -> Mapping[str, Any]:
        """Accept a SDK batch; props pass the server filter before storage."""
        db = session_factory()
        try:
            try:
                saved = _persist_batch(db, org_id, batch, request)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            db.close()
        return {"accepted": saved}

    @app.post("/api/v1/member/account/deletion", status_code=status.HTTP_202_ACCEPTED)
    def request_account_deletion(
        payload: AccountDeletionIn,
        background: BackgroundTasks,
    ) -> Mapping[str, Any]:
        """Accept the deletion request and run the purge in the background."""

        def run() -> None:
            session = session_factory()
            try:
                result = process_account_deletion(
                    session, payload.contact_id, payload.org_id, payload.reason
                )
                logger.info("account deletion finished: %s", result_as_dict(result))
            except ValueError:
                logger.info("no tracking data for %s, nothing to purge", payload.contact_id)
            except Exception:
                logger.exception("account deletion failed for %s", payload.contact_id)
            finally:
                session.close()

        background.add_task(run)
        return {
            "contact_id": str(payload.contact_id),
            "status": "pending",
            "queued": True,
        }

    @app.get("/healthz")
    def healthz() -> Mapping[str, str]:
        """Liveness probe; returns a fixed ok payload."""
        return {"status": "ok"}

    @app.get("/api/v1/member/tracking-links")
    def active_links_for(contact_id: uuid.UUID) -> Mapping[str, Any]:
        """Stub read used by the mini-program privacy page (S3-MINI)."""
        db = session_factory()
        try:
            rows = db.scalars(
                select(TrackIdentityLink.anon_track_id).where(
                    TrackIdentityLink.contact_id == contact_id,
                    TrackIdentityLink.deleted_at.is_(None),
                )
            ).all()
        finally:
            db.close()
        return {"contact_id": str(contact_id), "active_links": len(rows)}

    return app
