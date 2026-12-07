"""Acceptance criterion 4: the collection inventory lists all 13 events.

docs/tracking-collection-inventory.md is parsed by
query each of purpose, retention limit and identity flag, and
scripts/check_collection_inventory.py is the CI gate on top of it.  The tests
prove the document is complete and that the gate turns red when it is not.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

from conftest import child_env
from trackingsdk.catalogue_check import check_document, parse_inventory, verify_inventory
from trackingsdk.events import TRACK_EVENTS

ROOT = pathlib.Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "tracking-collection-inventory.md"
SCRIPT = ROOT / "scripts" / "check_collection_inventory.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=child_env(),
        timeout=120,
    )


def test_document_exists() -> None:
    assert DOC.is_file()
    assert DOC.stat().st_size > 2000


def test_all_thirteen_events_are_listed() -> None:
    rows = parse_inventory(DOC.read_text(encoding="utf-8"))
    assert len(TRACK_EVENTS) == 13
    assert {row.event for row in rows} == {e.code for e in TRACK_EVENTS}


def test_every_row_has_purpose_retention_and_identity_flag() -> None:
    by_event = {row.event: row for row in parse_inventory(DOC.read_text(encoding="utf-8"))}
    for event in TRACK_EVENTS:
        row = by_event[event.code]
        assert len(row.purpose) >= 6, event.code
        assert row.retention_days > 0, event.code
        assert row.links_identity == event.identity_bound, event.code


def test_verify_reports_no_errors() -> None:
    report = verify_inventory(DOC.read_text(encoding="utf-8"))
    assert report.ok, (report.errors, report.missing)
    assert len(report.rows) == 13
    assert any(row.links_identity for row in report.rows)


def test_machine_report_shape() -> None:
    report = check_document(DOC)
    assert report["ok"] is True
    assert report["event_count"] == 13
    assert report["events_in_document"] == 13
    assert report["missing"] == []
    assert len(report["events"]) == 13


def test_ci_gate_passes() -> None:
    result = _run("--json", str(ROOT / "docs" / "checks" / "ac4-inventory.json"))
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["ok"] is True
    assert report["events_in_document"] == 13


def test_ci_gate_turns_red_when_one_event_is_missing(tmp_path: pathlib.Path) -> None:
    text = DOC.read_text(encoding="utf-8")
    trimmed = "\n".join(line for line in text.splitlines() if "| `account_logout`" not in line)
    target = tmp_path / "inventory.md"
    target.write_text(trimmed, encoding="utf-8")
    result = _run("--doc", str(target))
    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert report["ok"] is False
    assert "account_logout" in report["missing"]


def test_ci_gate_turns_red_when_retention_is_blank(tmp_path: pathlib.Path) -> None:
    lines = DOC.read_text(encoding="utf-8").splitlines()
    patched = [
        line.replace("| 90 天 | No |", "| 长期 | No |") if line.startswith("| `page_view`") else line
        for line in lines
    ]
    assert patched != lines
    target = tmp_path / "inventory.md"
    target.write_text("\n".join(patched), encoding="utf-8")
    result = _run("--doc", str(target))
    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert report["ok"] is False
    assert any("page_view" in item for item in report["errors"])


def test_ci_gate_turns_red_when_identity_flag_is_blank(tmp_path: pathlib.Path) -> None:
    lines = DOC.read_text(encoding="utf-8").splitlines()
    patched = [
        line.replace("| 180 天 | Yes |", "| 180 天 | 未知 |") if line.startswith("| `member_login`") else line
        for line in lines
    ]
    assert patched != lines
    target = tmp_path / "inventory.md"
    target.write_text("\n".join(patched), encoding="utf-8")
    result = _run("--doc", str(target))
    assert result.returncode == 1
    assert json.loads(result.stdout)["ok"] is False
