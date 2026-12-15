#!/usr/bin/env python3
"""BENCH-153: backtest the dashboard's burndown projection against what really happened.

Opens a Workbench database read-only, projects the open work as of each date from the history known then, and
prints the projected 50%/85% days next to the days the same amount of work really took.

    python3 scripts/burndown_backtest.py path/to/copy-of-workbench.db 2026-12-01 2026-12-08 --tz -300
"""
import argparse
import calendar
import json
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workbench import burndown


def local_midnight(day: str, tz_minutes: int) -> float:
    return calendar.timegm(time.strptime(day, '%Y-%m-%d')) - tz_minutes * 60


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('database')
    parser.add_argument('dates', nargs='+', help='local dates (YYYY-MM-DD) to project from, at local midnight')
    parser.add_argument('--tz', type=int, default=0, help='UTC offset in minutes east of UTC')
    parser.add_argument('--project', default=None)
    args = parser.parse_args()
    db = sqlite3.connect(f'file:{args.database}?mode=ro', uri=True)
    try:
        for day in args.dates:
            result = burndown.backtest(db, args.project, local_midnight(day, args.tz), args.tz)
            sys.stdout.write(json.dumps(result, sort_keys=True) + '\n')
    finally:
        db.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
