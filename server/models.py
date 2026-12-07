"""SQLAlchemy 2 models of the tracking module.

Every business table carries the platform-wide field set:
id (UUID), org_id, site_id, created_at, created_by, updated_at, deleted_at.

Tables
  track_event_raw     - raw events as uploaded by the SDK
  track_identity_link - member to anonymous track id mapping
  track_agg_daily     - daily roll-up by contact
  track_op_log        - append-only operation log
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Declarative base for the tracking module."""


class BusinessMixin:
    """The platform-wide column set every business table must carry."""

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    site_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    deleted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TrackEventRaw(BusinessMixin, Base):
    """One uploaded tracking event."""

    __tablename__ = "track_event_raw"

    event: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    anon_track_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    occurred_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    props: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class TrackIdentityLink(BusinessMixin, Base):
    """Mapping between a member contact and the anonymous track id."""

    __tablename__ = "track_identity_link"

    contact_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=False, index=True)
    anon_track_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="crm")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (
        Index("ux_track_identity_link_contact", "contact_id", "anon_track_id", unique=True),
    )


class TrackAggDaily(BusinessMixin, Base):
    """Daily roll-up of events per contact; anonymous rows keep a NULL contact."""

    __tablename__ = "track_agg_daily"

    stat_date: Mapped[dt.date] = mapped_column(Date, nullable=False, index=True)
    event: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    anon_track_id: Mapped[str] = mapped_column(String(64), nullable=False)
    event_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class TrackOpLog(BusinessMixin, Base):
    """Append-only audit log written by the account deletion job."""

    __tablename__ = "track_op_log"

    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    subject_contact_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="done")


__all__ = [
    "Base",
    "BusinessMixin",
    "TrackAggDaily",
    "TrackEventRaw",
    "TrackIdentityLink",
    "TrackOpLog",
]
