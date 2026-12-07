"""Cross-check the collection inventory document against the event catalogue.

Acceptance criterion 4: docs/tracking-collection-inventory.md exists and lists
all 13 catalogue events with purpose, retention limit and the identity-link
flag.  The document is parsed as a Markdown table, so the check fails when a
row disappears, is renamed, or is left without a retention or identity flag.

The module is imported by both scripts/check_collection_inventory.py (CI gate)
and tests/test_ac4_inventory_doc.py.
"""

from __future__ import annotations

import dataclasses
import pathlib
import re

from .events import TRACK_EVENTS

DEFAULT_DOC = pathlib.Path("docs/tracking-collection-inventory.md")

_CODE = re.compile(r"^[a-z][a-z0-9_]*$")
_RETENTION = re.compile(r"(\d+)\s*(?:天|日|days?)")
_YES = re.compile(r"(?i)^(?:yes|y|true|是|关联)$")
_NO = re.compile(r"(?i)^(?:no|n|false|否|不关联)$")


@dataclasses.dataclass(frozen=True)
class InventoryRow:
    """One event row of the inventory document."""

    event: str
    collection: str
    purpose: str
    retention_text: str
    retention_days: int
    links_identity: bool


@dataclasses.dataclass(frozen=True)
class InventoryReport:
    rows: tuple[InventoryRow, ...]
    errors: tuple[str, ...]
    missing: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.errors and not self.missing and len(self.rows) == len(TRACK_EVENTS)


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _event_of(cell: str) -> str:
    token = cell.strip().strip("`").split("`")[0].strip()
    return token.strip("`").strip()


def parse_inventory(text: str) -> tuple[InventoryRow, ...]:
    """Read every event row of the inventory table.

    A row qualifies when its first cell starts with a catalogue event code and
    it has at least four columns.  Rows of other tables (the "not collected"
    table, whose first column is free text) are skipped by the code test.
    """
    rows: list[InventoryRow] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|") or set(stripped) <= set("|-: "):
            continue
        cells = _cells(stripped)
        if len(cells) < 4:
            continue
        event = _event_of(cells[0])
        if not _CODE.match(event):
            continue
        retention_text = cells[2]
        match = _RETENTION.search(retention_text)
        rows.append(
            InventoryRow(
                event=event,
                collection=cells[0],
                purpose=cells[1],
                retention_text=retention_text,
                retention_days=int(match.group(1)) if match else 0,
                links_identity=bool(_YES.match(cells[3].strip())),
            )
        )
    return tuple(rows)


def verify_inventory(text: str) -> InventoryReport:
    """Validate one document text against the catalogue."""
    rows = parse_inventory(text)
    by_event: dict[str, InventoryRow] = {}
    errors: list[str] = []
    for row in rows:
        if row.event in by_event:
            errors.append(f"duplicate row: {row.event}")
        by_event[row.event] = row
    known = {e.code for e in TRACK_EVENTS}
    for row in rows:
        if row.event not in known:
            errors.append(f"unknown event: {row.event}")
        if not _RETENTION.search(row.retention_text):
            errors.append(f"no retention limit: {row.event}")
        if not row.purpose or row.purpose in {"-", "用途"}:
            errors.append(f"no purpose: {row.event}")
    raw_flags = {
        _event_of(cells[0]): cells[3]
        for cells in (
            _cells(line.strip())
            for line in text.splitlines()
            if line.strip().startswith("|") and len(_cells(line.strip())) >= 4
        )
        if _CODE.match(_event_of(cells[0]))
    }
    for event, flag in raw_flags.items():
        if not (_YES.match(flag.strip()) or _NO.match(flag.strip())):
            errors.append(f"no identity flag: {event}")
    missing = tuple(e.code for e in TRACK_EVENTS if e.code not in by_event)
    return InventoryReport(rows=rows, errors=tuple(errors), missing=missing)


def check_document(path: pathlib.Path | None = None) -> dict[str, object]:
    """Validate the inventory document, returning a machine readable report."""
    target = pathlib.Path(path) if path is not None else DEFAULT_DOC
    base: dict[str, object] = {
        "document": target.as_posix(),
        "exists": target.exists(),
        "event_count": len(TRACK_EVENTS),
        "events_in_document": 0,
        "missing": [],
        "errors": [],
        "events": [],
        "ok": False,
    }
    if not target.exists():
        base["missing"] = [e.code for e in TRACK_EVENTS]
        return base
    report = verify_inventory(target.read_text(encoding="utf-8"))
    base["events_in_document"] = len(report.rows)
    base["missing"] = list(report.missing)
    base["errors"] = list(report.errors)
    base["events"] = [
        {
            "event": row.event,
            "purpose": row.purpose,
            "retention_days": row.retention_days,
            "links_identity": row.links_identity,
        }
        for row in report.rows
    ]
    base["ok"] = report.ok
    return base
