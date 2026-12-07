"""Shared fixtures: an in-memory SQLite schema, or PostgreSQL via env.

Set TRACK_TEST_PG_URL (for example postgresql+psycopg://user:secret@host:port/db)
to run the same suite on PostgreSQL 16.  Without it the suite runs on SQLite so
CI does not need a database server.
"""

from __future__ import annotations

import datetime as dt
import os
import sys
import tempfile
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from server.models import Base, TrackAggDaily, TrackEventRaw, TrackIdentityLink  # noqa: E402

def child_env() -> dict[str, str]:
    """Environment for child CI scripts: always UTF-8, whatever the console."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("PYTHONUTF8", "1")
    return env


ORG_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
SITE_ID = uuid.UUID("22222222-2222-4222-8222-222222222222")


def _engine() -> Engine:
    url = os.environ.get("TRACK_TEST_PG_URL", "").strip()
    if url:
        return create_engine(url, pool_pre_ping=True, future=True)
    # A file database per process keeps every connection on the same schema
    # (FastAPI background tasks open their own session), and is deleted when
    # the run ends.
    handle, path = tempfile.mkstemp(prefix="track-sdk-test-", suffix=".sqlite3")
    os.close(handle)
    os.unlink(path)
    engine = create_engine("sqlite+pysqlite:///" + path, future=True)
    engine._track_sqlite_file = path  # type: ignore[attr-defined]
    return engine


@pytest.fixture()
def engine() -> Iterator[Engine]:
    """Fresh schema (and, for SQLite, a fresh file) for every test."""
    eng = _engine()
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)
    eng.dispose()
    path = getattr(eng, "_track_sqlite_file", None)
    if path and os.path.exists(path):
        os.unlink(path)


@pytest.fixture()
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


@pytest.fixture()
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    dataset = session_factory()
    yield dataset
    dataset.close()


def seed_member_tracking(dataset: Session, contact_id: uuid.UUID, anon_id: str) -> dict[str, int]:
    """Create links, raw events and roll-up rows for one contact.

    Returns the number of rows created per table so tests can assert that the
    deletion changed exactly those rows.
    """
    now = dt.datetime.now(tz=dt.timezone.utc)
    links = [
        TrackIdentityLink(
            id=uuid.uuid4(),
            org_id=ORG_ID,
            site_id=SITE_ID,
            contact_id=contact_id,
            anon_track_id=anon_id,
            source="crm",
            active=True,
        ),
        TrackIdentityLink(
            id=uuid.uuid4(),
            org_id=ORG_ID,
            site_id=SITE_ID,
            contact_id=contact_id,
            anon_track_id=anon_id + "-old",
            source="mini",
            active=True,
        ),
    ]
    events = [
        TrackEventRaw(
            id=uuid.uuid4(),
            org_id=ORG_ID,
            site_id=SITE_ID,
            created_by=contact_id,
            event=code,
            contact_id=contact_id,
            anon_track_id=anon_id,
            session_id="sess-1",
            occurred_at=now,
            props={"page": "/index"},
        )
        for code in (
            "member_login",
            "my_tab_open",
            "account_logout",
            "resource_search",
            "intent_submit",
        )
    ]
    aggs = [
        TrackAggDaily(
            id=uuid.uuid4(),
            org_id=ORG_ID,
            site_id=SITE_ID,
            created_by=contact_id,
            stat_date=now.date(),
            event=code,
            contact_id=contact_id,
            anon_track_id=anon_id,
            event_count=3,
        )
        for code in ("member_login", "my_tab_open", "account_logout")
    ]
    dataset.add_all(links + events + aggs)
    dataset.commit()
    return {"links": len(links), "events": len(events), "aggs": len(aggs)}
