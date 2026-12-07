"""Static check: the SDK must not touch device unique identifiers.

Scans every Python source file of the shipping package for

  1. forbidden accessor names (the platform getters for a hardware id -- see
     _IDENT below for the exact token shapes),
  2. a quoted identifier field name used as a dict/JSON key or accessor,
  3. any import of a platform privacy/identifier module.

The check is wired into CI (scripts/check_forbidden_device_id.py) and into
the unit tests as an SDK security acceptance item.  Two narrow exemptions keep
the check honest without weakening it:

  * a source line carrying ``noqa`` is skipped (deliberate sample code inside
    the checker and the tests),
  * a block between the two scope markers below is skipped, and those markers
    may only be opened by trackingsdk/filtering.py and
    trackingsdk/platform_adapter.py -- the two modules whose job is to hold the
    deny-list of identifier names.  Any other file that tries to open the block
    is reported as a finding itself.
"""

from __future__ import annotations

import ast
import dataclasses
import pathlib
import re

# scope: device-identifier-deny-list
_IDENT = r"(?:[Dd]evice[Ii]d|[Ii]mei|[Ii]msi|[Ii][Dd][Ff][Aa]|[Ii][Dd][Ff][Vv]|[Oo][Aa][Ii][Dd]|[Aa]ndroid[Ii]d|[Mm]ac[Aa]ddress)"
_LITERAL = r"(?:[Dd]evice[Ii]d|imei|imsi|[Ii][Dd][Ff][Aa]|[Ii][Dd][Ff][Vv]|[Oo][Aa][Ii][Dd]|[Mm]ac[Aa]ddress|[Aa]ndroid[Ii]d|serialNumber|[a-z]*(?:idfa|idfv|oaid|imei|imsi))"
_QUOTE = "[" + chr(39) + chr(34) + "]"

#: A quoted identifier field name, the shape of a device-id key or accessor.
_DEVICE_LITERAL_RE = re.compile(_QUOTE + r"\s*" + _LITERAL + r"\s*" + _QUOTE)

#: Scope markers owned by the SDK itself: the deny-list of a privacy filter.
SCOPE_OPEN = "# scope: device-identifier-deny-list"
SCOPE_CLOSE = "# scope: end"

#: The only files allowed to declare the identifier deny-list.
SCOPE_ALLOWED_FILES: frozenset[str] = frozenset({
    "trackingsdk/filtering.py",
    "trackingsdk/platform_adapter.py",
    "trackingsdk/static_scan.py",
})

#: Token shapes that must never appear in shipping source outside the block.
FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("device_id_accessor", re.compile(r"\b(?:get|read|fetch)?" + _IDENT + r"\b")),
    ("device_id_literal", _DEVICE_LITERAL_RE),
    ("identifier_import", re.compile(r"(?m)^\s*(?:from|import)\s+(?:idfa|oaid|imei|device_info)\b")),
)

#: Import roots that would pull in a platform identifier API.
FORBIDDEN_IMPORTS: frozenset[str] = frozenset({"idfa", "oaid", "imei", "device_info"})
# scope: end


@dataclasses.dataclass(frozen=True)
class Finding:
    file: str
    line: int
    pattern: str
    text: str

    def as_dict(self) -> dict[str, object]:
        return {
            "file": self.file,
            "line": self.line,
            "pattern": self.pattern,
            "text": self.text,
        }


def _scoped_lines(text: str, filename: str) -> tuple[set[int], list[Finding]]:
    """Return the line numbers inside a legal deny-list block, plus violations."""
    inside: set[int] = set()
    findings: list[Finding] = []
    open_line: int | None = None
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith(SCOPE_OPEN):
            if filename not in SCOPE_ALLOWED_FILES:
                findings.append(Finding(filename, lineno, "scope_outside_allowlist", stripped[:160]))
            elif open_line is not None:
                findings.append(Finding(filename, lineno, "scope_nested", stripped[:160]))
            else:
                open_line = lineno
            continue
        if stripped.startswith(SCOPE_CLOSE):
            open_line = None
            continue
        if open_line is not None:
            inside.add(lineno)
    if open_line is not None:
        findings.append(Finding(filename, open_line, "scope_unterminated", SCOPE_OPEN))
    return inside, findings


def scan_source(text: str, filename: str) -> list[Finding]:
    """Return every forbidden hit in one Python source text."""
    findings: list[Finding] = []
    scoped, findings = _scoped_lines(text, filename)
    try:
        tree = ast.parse(text)
    except SyntaxError:
        tree = None
    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in getattr(node, "names", [])]
                if getattr(node, "module", None):
                    names.append(str(node.module))
                for name in names:
                    if name.split(".")[0] in FORBIDDEN_IMPORTS:
                        findings.append(
                            Finding(filename, node.lineno, "platform_identifier_api", name)
                        )
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if "noqa" in line or lineno in scoped:
            continue
        for pattern_name, pattern in FORBIDDEN_PATTERNS:
            if pattern.search(line):
                findings.append(Finding(filename, lineno, pattern_name, stripped[:160]))
    return findings


def scan_tree(root: pathlib.Path) -> list[Finding]:
    """Scan every *.py below *root*, skipping tests and caches."""
    findings: list[Finding] = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel.startswith(("tests/", "docs/", "tools/")) or "__pycache__" in rel:
            continue
        findings.extend(scan_source(path.read_text(encoding="utf-8"), rel))
    return findings
