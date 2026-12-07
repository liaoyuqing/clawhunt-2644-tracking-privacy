"""Engine and session factory; every setting comes from the environment.

DATABASE_URL is required.  When it is absent the module raises instead of
falling back to a hard coded default, so a misconfigured deployment fails
loudly rather than silently writing to the wrong database.
"""

from __future__ import annotations

import os
from typing import Iterator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

ENV_DATABASE_URL = "DATABASE_URL"
ENV_DB_ECHO = "TRACK_DB_ECHO"


class MissingDatabaseUrl(RuntimeError):
    """Raised when DATABASE_URL is not set in the environment."""


def database_url() -> str:
    """Read and validate DATABASE_URL."""
    url = os.environ.get(ENV_DATABASE_URL, "").strip()
    if not url:
        raise MissingDatabaseUrl(f"{ENV_DATABASE_URL} must be set in the environment")
    return url


def make_engine(url: str | None = None) -> Engine:
    """Create an engine for the given URL or for the one from the environment."""
    return create_engine(
        url or database_url(),
        echo=os.environ.get(ENV_DB_ECHO, "0") == "1",
        pool_pre_ping=True,
        future=True,
    )


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Session factory with expire_on_commit disabled for background tasks."""
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Context manager yielding a session and closing it afterwards."""
    db = factory()
    try:
        yield db
    finally:
        db.close()
