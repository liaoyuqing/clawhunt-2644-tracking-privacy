"""Acceptance criterion 3: no third-party analytics SDK in the dependency list.

The CI gate is scripts/check_no_analytics_sdk.py.  These tests prove it passes
on the shipped manifests and that it turns red when an analytics SDK is added,
so the gate is not vacuous.
"""

from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys

import pytest

from conftest import child_env
from trackingsdk.manifest_scan import (
    ANALYTICS_SDK_DENYLIST,
    ManifestScanResult,
    scan_manifests,
)

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_no_analytics_sdk.py"
MANIFESTS = ("requirements.txt", "requirements-analytics-check.txt")


def _run(script: pathlib.Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=child_env(),
        timeout=120,
    )


def test_ci_gate_passes_on_shipped_manifests() -> None:
    result = _run(SCRIPT, "--json", str(ROOT / "docs" / "checks" / "ac3-manifest-scan.json"))
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["ok"] is True
    assert report["analytics_sdks"] == []
    assert report["packages_checked"] >= 2


def test_scan_result_names_every_manifest() -> None:
    result: ManifestScanResult = scan_manifests(ROOT, MANIFESTS)
    assert result.ok is True
    assert {p.name for p in result.manifests} == set(MANIFESTS)


@pytest.mark.parametrize(
    "line",
    [
        "analytics-python==1.4.0",
        "mixpanel==4.10.0",
        "segment-analytics-python",
        "sentry-sdk==1.40.0",
        "google-analytics-data",
        "umeng-common",
        "amplitude-analytics",
    ],
)
def test_ci_gate_turns_red_when_an_analytics_sdk_is_added(tmp_path: pathlib.Path, line: str) -> None:
    for name in MANIFESTS:
        shutil.copy(ROOT / name, tmp_path / name)
    with (tmp_path / "requirements.txt").open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    result = _run(SCRIPT, "--root", str(tmp_path))
    assert result.returncode == 1, result.stdout
    report = json.loads(result.stdout)
    assert report["ok"] is False
    flagged = {item["detail"].split("==")[0].strip().lower() for item in report["analytics_sdks"]}
    assert flagged, report


def test_denylist_covers_the_usual_vendors() -> None:
    expected = {
        "analytics_python",
        "mixpanel",
        "sentry_sdk",
        "google_analytics_data",
        "amplitude_analytics",
        "segment_analytics_python",
    }
    assert expected.issubset(ANALYTICS_SDK_DENYLIST)


def test_runtime_dependencies_are_only_the_platform_stack() -> None:
    declared = {
        line.split("==")[0].split(">=")[0].strip().lower()
        for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert declared.isdisjoint(ANALYTICS_SDK_DENYLIST)
    assert "fastapi" in declared
    assert "sqlalchemy" in declared
