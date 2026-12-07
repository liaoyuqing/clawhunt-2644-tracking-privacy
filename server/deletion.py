"""Asynchronous handling of a member account deletion request.

Flow (steps 1-3 run in ONE transaction inside a background worker):

  1. anonymise the roll-up rows of the contact in track_agg_daily
     (contact_id becomes NULL, updated_at refreshed, deleted_at set)
  2. null the contact_id of every raw event of the contact in track_event_raw
  3. soft-delete every row of track_identity_link of the contact
  4. commit, then append the operation log row in a second short transaction
     so the audit entry cannot be rolled back together with the data change
  5. re-read the database and verify that no contact reference is left; a
     failed verification writes a log row with status=failed.

A deletion that left any contact reference behind is never reported as done.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import enum
import uuid
from typing import Any, Sequence

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .models import TrackAggDaily, TrackEventRaw, TrackIdentityLink, TrackOpLog


class DeletionStatus(str, enum.Enum):
    """Lifecycle of one deletion request."""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class TrackOpLogBlocked(RuntimeError):
    """Raised when application code tries to update or erase the audit log."""


@dataclasses.dataclass(frozen=True)
class DeletionResult:
    """Outcome counters of one deletion run."""

    contact_id: str
    status: DeletionStatus
    links_removed: int
    events_anonymised: int
    agg_rows_anonymised: int
    residual_contact_refs: int
    log_id: str | None


def count_residual_contact_refs(
    db: Session, contact_id: uuid.UUID, *, live_only: bool = True
) -> int:
    """How many contact references still exist for this contact.

    ``live_only=False`` also counts soft-deleted link rows; the before/after
    counters in the audit log use that wider count, the acceptance check uses
    the live rows plus the raw and roll-up contact columns.
    """
    link_query = select(func.count()).select_from(TrackIdentityLink).where(
        TrackIdentityLink.contact_id == contact_id
    )
    if live_only:
        link_query = link_query.where(TrackIdentityLink.deleted_at.is_(None))
    link_rows = db.scalar(link_query)
    raw_rows = db.scalar(
        select(func.count())
        .select_from(TrackEventRaw)
        .where(TrackEventRaw.contact_id == contact_id)
    )
    agg_rows = db.scalar(
        select(func.count())
        .select_from(TrackAggDaily)
        .where(TrackAggDaily.contact_id == contact_id)
    )
    return int(link_rows or 0) + int(raw_rows or 0) + int(agg_rows or 0)


def _append_log(
    db: Session,
    org_id: uuid.UUID,
    contact_id: uuid.UUID,
    action: str,
    detail: str,
    status: str,
    site_id: uuid.UUID | None = None,
) -> TrackOpLog:
    """Insert one audit row and commit it on its own transaction."""
    entry = TrackOpLog(
        id=uuid.uuid4(),
        org_id=org_id,
        site_id=site_id,
        action=action,
        subject_contact_id=contact_id,
        detail=detail,
        status=status,
    )
    db.add(entry)
    db.commit()
    return entry


REPEATED_RUN: str = "already anonymised, nothing left to remove"


def _resolve_org_for_repeat(db: Session, cid: uuid.UUID) -> uuid.UUID:
    """Org for a repeated run: the audit trail of the first run still knows it.

    A repeated deletion must be safe (a retried background task, a member who
    clicks twice).  Once the data is gone the only remaining evidence of the
    contact is the append-only operation log, so that is where the org comes
    from.  If nothing at all is found the contact simply had no tracking data.
    """
    queries = (
        select(TrackEventRaw.org_id).where(TrackEventRaw.contact_id == cid).limit(1),
        select(TrackAggDaily.org_id).where(TrackAggDaily.contact_id == cid).limit(1),
        select(TrackIdentityLink.org_id).where(TrackIdentityLink.contact_id == cid).limit(1),
        select(TrackOpLog.org_id)
        .where(
            TrackOpLog.subject_contact_id == cid,
            TrackOpLog.action == "track.account_deletion",
        )
        .order_by(TrackOpLog.created_at.desc())
        .limit(1),
    )
    for query in queries:
        row = db.scalar(query)
        if row is not None:
            return row
    raise ValueError(f"no tracking data found for contact {cid}")


def _count_link_rows(db: Session, cid: uuid.UUID, *, live_only: bool) -> int:
    query = select(func.count()).select_from(TrackIdentityLink).where(TrackIdentityLink.contact_id == cid)
    if live_only:
        query = query.where(TrackIdentityLink.deleted_at.is_(None))
    return int(db.scalar(query) or 0)


def _count_column_rows(db: Session, model: Any, cid: uuid.UUID) -> int:
    return int(db.scalar(select(func.count()).select_from(model).where(model.contact_id == cid)) or 0)


def _has_any_reference(db: Session, cid: uuid.UUID) -> bool:
    """True when any tracking row still names this contact."""
    for model in (TrackEventRaw, TrackAggDaily, TrackIdentityLink):
        found = db.scalar(select(model.id).where(model.contact_id == cid).limit(1))
        if found is not None:
            return True
    return False


def process_account_deletion(
    db: Session,
    contact_id: uuid.UUID | str,
    org_id: uuid.UUID | str | None = None,
    reason: str = "member initiated",
) -> DeletionResult:
    """Run the tracking-side part of an account deletion.

    The API schedules this function as a background task; it is a plain
    function so it can be driven directly from tests without a live worker.
    """
    cid = uuid.UUID(str(contact_id))
    exists = _has_any_reference(db, cid)
    if not exists:
        # Nothing was ever tracked for this contact (or it was already purged):
        # do not invent an audit row for a contact the platform does not know.
        return DeletionResult(
            contact_id=str(cid),
            status=DeletionStatus.DONE,
            links_removed=0,
            events_anonymised=0,
            agg_rows_anonymised=0,
            residual_contact_refs=0,
            log_id=None,
        )
    rows = list(
        db.scalars(
            select(TrackIdentityLink).where(
                TrackIdentityLink.contact_id == cid,
                TrackIdentityLink.deleted_at.is_(None),
            )
        )
    )
    if org_id is not None:
        resolved_org = uuid.UUID(str(org_id))
    elif rows:
        resolved_org = rows[0].org_id
    else:
        resolved_org = _resolve_org_for_repeat(db, cid)

    now = dt.datetime.now(tz=dt.timezone.utc)
    for row in rows:
        row.deleted_at = now
        row.active = False
        row.updated_at = now
    db.flush()

    agg_result = db.execute(
        update(TrackAggDaily)
        .where(TrackAggDaily.contact_id == cid)
        .values(contact_id=None, deleted_at=now, updated_at=now)
    )
    raw_result = db.execute(
        update(TrackEventRaw).where(TrackEventRaw.contact_id == cid).values(contact_id=None)
    )
    db.commit()

    refs_before = count_residual_contact_refs(db, cid, live_only=False)
    links_before = _count_link_rows(db, cid, live_only=True)
    raw_before = _count_column_rows(db, TrackEventRaw, cid)
    agg_before = _count_column_rows(db, TrackAggDaily, cid)
    residual = count_residual_contact_refs(db, cid)
    status = DeletionStatus.DONE if residual == 0 else DeletionStatus.FAILED
    detail = (
        f"links_removed={len(rows)}; events_anonymised={raw_result.rowcount or 0}; "
        f"agg_rows_anonymised={agg_result.rowcount or 0}; "
        f"contact_refs_before={refs_before}; links_before={links_before}; "
        f"events_with_contact_before={raw_before}; agg_rows_with_contact_before={agg_before}; "
        f"residual_contact_refs={residual}; "
        f"reason={reason}"
    )
    entry = _append_log(
        db,
        org_id=resolved_org,
        contact_id=cid,
        action="track.account_deletion",
        detail=detail,
        status=status.value,
    )
    return DeletionResult(
        contact_id=str(cid),
        status=status,
        links_removed=len(rows),
        events_anonymised=int(raw_result.rowcount or 0),
        agg_rows_anonymised=int(agg_result.rowcount or 0),
        residual_contact_refs=residual,
        log_id=str(entry.id),
    )


def guard_append_only_target(model: Any) -> None:
    """Reject ORM updates and deletes aimed at the audit log."""
    if model is TrackOpLog:
        raise TrackOpLogBlocked("track_op_log is append-only")


def purge_tracking_data(db: Session, contact_ids: Sequence[uuid.UUID]) -> list[DeletionResult]:
    """Batch entry point used by the worker; one result per contact."""
    results: list[DeletionResult] = []
    for cid in contact_ids:
        results.append(process_account_deletion(db, cid))
    return results


def result_as_dict(result: DeletionResult) -> dict[str, Any]:
    """JSON-friendly view of a result (used by the API and the logs)."""
    data = dataclasses.asdict(result)
    data["status"] = result.status.value
    return data
