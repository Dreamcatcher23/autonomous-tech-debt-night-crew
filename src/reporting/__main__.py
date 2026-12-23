from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.reporting.morning_report import build_morning_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.reporting",
        description="Write a morning report from the execution history.",
    )
    parser.add_argument("--db", default="data/nightcrew.db",
                        help="SQLite history file (opened read-only).")
    parser.add_argument("--since", default=None,
                        help="ISO start time (UTC). Default: 24 hours ago.")
    parser.add_argument("--until", default=None,
                        help="ISO end time (UTC). Default: now.")
    parser.add_argument("--output", default=None,
                        help="Write to this file instead of stdout.")
    args = parser.parse_args(argv)

    now = datetime.now(timezone.utc)
    until = args.until or now.isoformat()
    since = args.since or (now - timedelta(hours=24)).isoformat()

    try:
        report = build_morning_report(args.db, since=since, until=until)
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.output:
        Path(args.output).write_text(report, encoding="utf-8", newline="\n")
    else:
        print(report)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
