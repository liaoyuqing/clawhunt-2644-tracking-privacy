"""CI gate: the SDK must not call any device unique identifier API.

Runs trackingsdk.static_scan over the shipping package and exits 1 when any
match is found.  --selftest injects a deliberately offending sample and
must report a hit, proving the scanner is not vacuous.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trackingsdk.static_scan import scan_source, scan_tree
def _force_utf8_streams() -> None:
    """Keep Chinese detail text printable on a GBK console (CI runner)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)
            except (ValueError, OSError):
                continue

OFFENDING_SAMPLE = (
    "from trackingsdk.platform_adapter import WeAppPlatformAdapter\n"
    "def leak(wx):\n"
    "    adapter = WeAppPlatformAdapter(wx)\n"
    "    return adapter.getDeviceId()  # noqa: deliberate selftest sample\n"
)


def main(argv: list[str] | None = None) -> int:
    _force_utf8_streams()
    parser = argparse.ArgumentParser(description="Static check for device id access")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--json", dest="json_out", default=None)
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args(argv)
    root = pathlib.Path(args.root)
    findings = scan_tree(root)
    report = {
        "root": root.as_posix(),
        "scanned_package": "trackingsdk",
        "findings": [f.as_dict() for f in findings],
        "ok": not findings,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.json_out:
        pathlib.Path(args.json_out).write_text(text + "\n", encoding="utf-8")
    exit_code = 0 if report["ok"] else 1
    if args.selftest:
        sample = scan_source(OFFENDING_SAMPLE, "selftest_offending_sample.py")
        print(json.dumps({"selftest_findings": len(sample), "sample": OFFENDING_SAMPLE}))
        if not sample:
            print("SELFTEST FAILED: scanner missed a deliberate identifier access")
            return 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
