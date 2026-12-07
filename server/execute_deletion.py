"""Command line entry point of the tracking module.

The settings are environment only:

    DATABASE_URL  - SQLAlchemy URL of the PostgreSQL 16 database, required
    TRACK_ORG_ID  - organisation UUID the deployment writes for, required
    TRACK_DB_ECHO - optional, "1" prints SQL

Purging a batch of contacts (retention sweep or support request) runs through
the same function the HTTP background task uses, so the audit log entries and
the verification step are identical.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid

from .db import make_engine, make_session_factory
from .deletion import process_account_deletion, result_as_dict

ENV_ORG_ID = "TRACK_ORG_ID"


def _org_id() -> uuid.UUID:
    raw = os.environ.get(ENV_ORG_ID, "").strip()
    if not raw:
        raise SystemExit(f"{ENV_ORG_ID} must be set in the environment")
    return uuid.UUID(raw)


def cmd_purge(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="trackingsdk purge")
    parser.add_argument("--contact", action="append", required=True, help="contact UUID, repeatable")
    parser.add_argument("--reason", default="retention sweep")
    args = parser.parse_args(argv)
    engine = make_engine()
    factory = make_session_factory(engine)
    results = []
    for raw in args.contact:
        session = factory()
        try:
            result = process_account_deletion(
                session, uuid.UUID(raw), _org_id(), args.reason
            )
            results.append(result_as_dict(result))
        finally:
            session.close()
    engine.dispose()
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0 if all(item["status"] in {"done"} for item in results) else 1


COMMANDS = {"purge": cmd_purge}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in COMMANDS:
        print("usage: python -m server.execute_deletion {purge} ...", file=sys.stderr)
        return 2
    return COMMANDS[argv[0]](argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())