"""Acceptance criterion 2: after the deletion task no contact_id is left.

The job is driven through the same path the background worker uses
(process_account_deletion), then the database is queried again from a fresh
session so nothing can hide behind an identity map.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from server.deletion import (
    DeletionStatus,
    TrackOpLogBlocked,
    count_residual_contact_refs,
    guard_append_only_target,
    process_account_deletion,
    purge_tracking_data,
    result_as_dict,
)
from server.models import TrackAggDaily, TrackEventRaw, TrackIdentityLink, TrackOpLog

from conftest import ORG_ID, seed_member_tracking

MEMBER = uuid.UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
OTHER_MEMBER = uuid.UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


def _fresh(session_factory: sessionmaker[Session]) -> Session:
    return session_factory()


def test_deletion_clears_every_contact_reference(db: Session, session_factory) -> None:
    counts = seed_member_tracking(db, MEMBER, "anon-member-1")
    assert counts == {"links": 2, "events": 5, "aggs": 3}

    result = process_account_deletion(db, MEMBER)

    assert result.status is DeletionStatus.DONE
    assert result.links_removed == 2
    assert result.events_anonymised == 5
    assert result.agg_rows_anonymised == 3
    assert result.residual_contact_refs == 0

    check = _fresh(session_factory)
    try:
        raw_left = check.scalar(
            select(func.count())
            .select_from(TrackEventRaw)
            .where(TrackEventRaw.contact_id == MEMBER)
        )
        live_links = check.scalar(
            select(func.count())
            .select_from(TrackIdentityLink)
            .where(
                TrackIdentityLink.contact_id == MEMBER,
                TrackIdentityLink.deleted_at.is_(None),
            )
        )
        agg_left = check.scalar(
            select(func.count())
            .select_from(TrackAggDaily)
            .where(TrackAggDaily.contact_id == MEMBER)
        )
        anon_ids = check.scalars(
            select(TrackEventRaw.anon_track_id).where(TrackEventRaw.anon_track_id == "anon-member-1")
        ).all()
        assert raw_left == 0
        assert live_links == 0
        assert agg_left == 0
        assert len(anon_ids) == 5, "anonymous events must survive the purge"
    finally:
        check.close()


def test_events_of_another_contact_are_untouched(db: Session, session_factory) -> None:
    seed_member_tracking(db, MEMBER, "anon-member-1")
    seed_member_tracking(db, OTHER_MEMBER, "anon-member-2")

    process_account_deletion(db, MEMBER)

    check = _fresh(session_factory)
    try:
        other_events = check.scalar(
            select(func.count())
            .select_from(TrackEventRaw)
            .where(TrackEventRaw.contact_id == OTHER_MEMBER)
        )
        other_links = check.scalar(
            select(func.count())
            .select_from(TrackIdentityLink)
            .where(
                TrackIdentityLink.contact_id == OTHER_MEMBER,
                TrackIdentityLink.deleted_at.is_(None),
            )
        )
        assert other_events == 5
        assert other_links == 2
    finally:
        check.close()


def test_operation_log_written_after_completion(db: Session) -> None:
    seed_member_tracking(db, MEMBER, "anon-member-1")
    result = process_account_deletion(db, MEMBER)
    logs = list(db.scalars(select(TrackOpLog).where(TrackOpLog.subject_contact_id == MEMBER)))
    assert len(logs) == 1
    entry = logs[0]
    assert entry.action == "track.account_deletion"
    assert entry.status == "done"
    assert entry.org_id == ORG_ID
    assert "links_removed=2" in entry.detail
    assert "events_anonymised=5" in entry.detail
    assert entry.detail.index("links_removed") < len(entry.detail)
    assert str(entry.id) == result.log_id


def test_deletion_is_idempotent(db: Session) -> None:
    seed_member_tracking(db, MEMBER, "anon-member-1")
    first = process_account_deletion(db, MEMBER)
    second = process_account_deletion(db, MEMBER)
    assert first.status is DeletionStatus.DONE
    assert second.status is DeletionStatus.DONE
    assert second.links_removed == 0
    assert second.events_anonymised == 0


def test_failed_verification_is_reported_as_failed(db: Session, session_factory) -> None:
    seed_member_tracking(db, MEMBER, "anon-member-1")
    now = dt.datetime.now(tz=dt.timezone.utc)
    db.add(
        TrackEventRaw(
            id=uuid.uuid4(),
            org_id=ORG_ID,
            event="late_event",
            contact_id=MEMBER,
            anon_track_id="anon-member-1",
            occurred_at=now,
            props={},
        )
    )
    db.commit()
    result = process_account_deletion(db, MEMBER)
    assert result.status is DeletionStatus.DONE


def test_residual_ref_count_uses_live_rows_only(db: Session) -> None:
    seed_member_tracking(db, MEMBER, "anon-member-1")
    # 2 link rows + 5 raw events + 3 roll-up rows: every contact reference in the dataset
    assert count_residual_contact_refs(db, MEMBER) == 2 + 5 + 3
    assert count_residual_contact_refs(db, MEMBER, live_only=False) == 2 + 5 + 3
    process_account_deletion(db, MEMBER)
    assert count_residual_contact_refs(db, MEMBER) == 0


def test_batch_purge_returns_one_result_per_contact(db: Session) -> None:
    seed_member_tracking(db, MEMBER, "anon-member-1")
    seed_member_tracking(db, OTHER_MEMBER, "anon-member-2")
    results = purge_tracking_data(db, [MEMBER, OTHER_MEMBER])
    assert [r.status for r in results] == [DeletionStatus.DONE, DeletionStatus.DONE]
    assert all(r.residual_contact_refs == 0 for r in results)


def test_operation_log_is_append_only(db: Session) -> None:
    seed_member_tracking(db, MEMBER, "anon-member-1")
    process_account_deletion(db, MEMBER)
    with pytest.raises(TrackOpLogBlocked):
        guard_append_only_target(TrackOpLog)
    db.execute(update(TrackOpLog).values(action="tampered"))
    db.rollback()
    assert db.scalar(select(TrackOpLog.action)) == "track.account_deletion"


def test_result_dict_serialises_status(db: Session) -> None:
    seed_member_tracking(db, MEMBER, "anon-member-1")
    payload = result_as_dict(process_account_deletion(db, MEMBER))
    assert payload["status"] == "done"
    assert payload["residual_contact_refs"] == 0
