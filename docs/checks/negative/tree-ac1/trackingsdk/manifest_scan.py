"""Dependency manifest scanning: no third-party analytics SDK (AC3).

The shipping product may declare the web stack it runs on (FastAPI,
SQLAlchemy, the pg driver) but must not pull in an analytics, attribution or
APM SDK: every tracking event is written to the customer own database and
nothing is forwarded to a third party.

Two normalisation rules make the deny list hard to dodge by spelling:

  * package names are lower-cased and "-", "." and "_" collapse to "_"
    (analytics-python, analytics.python and Analytics_Python normalise alike),
  * a declared package matches a denied vendor when it equals the denied name
    or extends it with an underscore-separated suffix (mixpanel_python matches
    mixpanel, but mixing_panels does not).
"""

from __future__ import annotations

import dataclasses
import json
import pathlib
import re

ANALYTICS_SDK_DENYLIST: frozenset[str] = frozenset({
    "mixpanel",
    "amplitude_analytics",
    "amplitude",
    "google_analytics_data",
    "google_analytics",
    "firebase_analytics",
    "firebase_admin",
    "sentry_sdk",
    "sentry_sdk_flask",
    "segment_analytics_python",
    "analytics_python",
    "analytics_js",
    "posthog",
    "countly_sdk",
    "umeng_common",
    "umeng_analytics",
    "growingio",
    "thinkingdata_analytics",
    "ta_analytics",
    "webtrends",
    "appsflyer",
    "heap_analytics",
    "matomo",
    "piwik",
    "appmetrica",
    "microsoft_clarity",
    "clarity_js",
})

REQUIREMENT_FILES: tuple[str, ...] = (
    "requirements.txt",
    "requirements-analytics-check.txt",
)

MIRROR_PAIRS: tuple[tuple[str, str], ...] = (
    ("requirements.txt", "requirements-analytics-check.txt"),
)

_NORMALISE = re.compile(r"[-_.]+")
_REQ_NAME = re.compile(r"^[ \t]*([A-Za-z0-9][A-Za-z0-9._-]*)")
_IMPORT = re.compile(r"^[ \t]*(?:from|import)[ \t]+([A-Za-z_][A-Za-z0-9_]*)")
_SOURCE_GLOBS: tuple[str, ...] = ("trackingsdk/**/*.py", "server/**/*.py")


@dataclasses.dataclass(frozen=True)
class Violation:
    check: str
    detail: str
    source: str

    def as_dict(self) -> dict[str, str]:
        return {"check": self.check, "detail": self.detail, "source": self.source}


@dataclasses.dataclass(frozen=True)
class ManifestScanResult:
    manifests: tuple[pathlib.Path, ...]
    declared: tuple[str, ...]
    violations: tuple[Violation, ...]

    @property
    def ok(self) -> bool:
        return not self.violations

    @property
    def analytics_sdks(self) -> list[dict[str, str]]:
        wanted = {"requirement_is_analytics_sdk", "package_is_analytics_sdk", "import_is_analytics_sdk"}
        return [v.as_dict() for v in self.violations if v.check in wanted]

    @property
    def packages_checked(self) -> int:
        return len(self.declared)

    def as_dict(self) -> dict[str, object]:
        return {
            "manifests": [m.as_posix() for m in self.manifests],
            "packages_checked": self.packages_checked,
            "declared_dependencies": list(self.declared),
            "deny_list_size": len(ANALYTICS_SDK_DENYLIST),
            "analytics_sdks": self.analytics_sdks,
            "violations": [v.as_dict() for v in self.violations],
            "ok": self.ok,
        }


def normalise(name: str) -> str:
    return _NORMALISE.sub("_", name.strip().lower())


def deny_hits(name: str) -> list[str]:
    """Deny-list entries matched by *name* (exact or underscore-suffixed)."""
    norm = normalise(name)
    return [d for d in sorted(ANALYTICS_SDK_DENYLIST) if norm == d or norm.startswith(d + "_")]


def parse_requirements(text: str) -> list[tuple[str, str]]:
    """Return (normalised package name, raw line) for every requirement."""
    entries: list[tuple[str, str]] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        match = _REQ_NAME.match(line)
        if match:
            entries.append((normalise(match.group(1)), line))
    return entries


def _check_requirements(root: pathlib.Path, found: list[pathlib.Path]) -> tuple[list[str], list[Violation]]:
    violations: list[Violation] = []
    declared: list[str] = []
    for filename in REQUIREMENT_FILES:
        path = root / filename
        if not path.is_file():
            continue
        found.append(path)
        for name, line in parse_requirements(path.read_text(encoding="utf-8")):
            if path.name == "requirements.txt":
                declared.append(name)
            for hit in deny_hits(name):
                violations.append(Violation("requirement_is_analytics_sdk", line, filename))
    if not (root / "requirements.txt").is_file():
        violations.append(Violation("manifest_missing", "requirements.txt", "requirements.txt"))
    return sorted(declared), violations


def _check_mirror(root: pathlib.Path) -> list[Violation]:
    violations: list[Violation] = []
    for primary, mirror in MIRROR_PAIRS:
        primary_path = root / primary
        mirror_path = root / mirror
        if not mirror_path.is_file():
            violations.append(Violation("mirror_missing", mirror, mirror))
            continue
        if not primary_path.is_file():
            continue
        want = sorted(n for n, _ in parse_requirements(primary_path.read_text(encoding="utf-8")))
        got = sorted(n for n, _ in parse_requirements(mirror_path.read_text(encoding="utf-8")))
        for name in sorted(set(want) - set(got)):
            violations.append(Violation("mirror_out_of_sync", name + " declared but not mirrored", mirror))
        for name in sorted(set(got) - set(want)):
            violations.append(Violation("mirror_out_of_sync", name + " mirrored but not declared", mirror))
    return violations


def _check_node_packages(root: pathlib.Path) -> list[Violation]:
    path = root / "package.json"
    if not path.is_file():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    violations: list[Violation] = []
    for section in ("dependencies", "devDependencies", "peerDependencies"):
        for name in payload.get(section, {}):
            for hit in deny_hits(name):
                violations.append(Violation("package_is_analytics_sdk", name, "package.json"))
    return violations


def _check_imports(root: pathlib.Path) -> list[Violation]:
    violations: list[Violation] = []
    for pattern in _SOURCE_GLOBS:
        for path in sorted(root.glob(pattern)):
            rel = path.relative_to(root).as_posix()
            if "__pycache__" in rel:
                continue
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                match = _IMPORT.match(line)
                if not match:
                    continue
                for hit in deny_hits(match.group(1)):
                    violations.append(
                        Violation("import_is_analytics_sdk", line.strip(), rel + ":" + str(lineno))
                    )
    return violations


def scan_manifests(root: pathlib.Path, manifests: tuple[str, ...] | None = None) -> ManifestScanResult:
    """Scan every dependency manifest below *root*."""
    root = pathlib.Path(root)
    found: list[pathlib.Path] = []
    declared, violations = _check_requirements(root, found)
    violations += _check_mirror(root)
    violations += _check_node_packages(root)
    violations += _check_imports(root)
    if manifests is not None:
        missing = [m for m in manifests if not (root / m).is_file()]
        for name in missing:
            violations.append(Violation("manifest_missing", name, name))
    return ManifestScanResult(
        manifests=tuple(found),
        declared=tuple(declared),
        violations=tuple(violations),
    )
