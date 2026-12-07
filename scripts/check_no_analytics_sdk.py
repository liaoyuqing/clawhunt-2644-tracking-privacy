"""CI gate: the dependency list must not contain a third-party analytics SDK.

Checks (any failure exits 1):

  1. every requirement file under --root is parsed and each declared package
     is compared with the analytics/attribution/APM deny list;
  2. package.json dependencies, when present, are compared with the same list;
  3. the shipping sources (trackingsdk/, server/) are scanned for imports of a
     denied package;
  4. requirements-analytics-check.txt mirrors requirements.txt exactly, so a
     new dependency cannot be added to only one of them.

Usage
    python scripts/check_no_analytics_sdk.py --root . --json docs/checks/ac3.json
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trackingsdk.manifest_scan import scan_manifests  # noqa: E402
def _force_utf8_streams() -> None:
    """Keep Chinese detail text printable on a GBK console (CI runner)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)
            except (ValueError, OSError):
                continue




def main(argv: list[str] | None = None) -> int:
    _force_utf8_streams()
    parser = argparse.ArgumentParser(description="Fail when a third-party analytics SDK is declared")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--json", dest="json_out", default=None)
    args = parser.parse_args(argv)
    result = scan_manifests(pathlib.Path(args.root))
    report = result.as_dict()
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.json_out:
        target = pathlib.Path(args.json_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
