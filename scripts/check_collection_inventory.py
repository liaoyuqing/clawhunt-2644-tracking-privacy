"""CI check for the collection inventory document (acceptance criterion 4).

Verifies that docs/tracking-collection-inventory.md exists and that every one
of the 13 catalogue events has a row with purpose, retention and the
identity-link flag.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trackingsdk.catalogue_check import check_document


def _force_utf8_streams() -> None:
    """Keep Chinese purpose text printable on a GBK console (CI runner)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)
            except (ValueError, OSError):
                continue


def main(argv: list[str] | None = None) -> int:
    _force_utf8_streams()
    parser = argparse.ArgumentParser(description="Validate the tracking collection inventory")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--doc", default=None, help="inventory document to validate")
    parser.add_argument("--json", dest="json_out", default=None)
    args = parser.parse_args(argv)
    root = pathlib.Path(args.root)
    target = pathlib.Path(args.doc) if args.doc else root / "docs" / "tracking-collection-inventory.md"
    report = check_document(target)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.json_out:
        out = pathlib.Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
