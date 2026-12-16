#!/usr/bin/env python3
"""BENCH-164: replay the last 30 days and compare every burndown method with what really happened.

Opens a Workbench database read-only. For each of the last --days local midnights before --now, each method in
burndown.METHODS forecasts the open P0-P1 and P0-P2 work from what was known then; the table shows the typical
(median) and mean absolute error in days. Add --days-detail to print each replayed day of one method.

    python3 scripts/burndown_backtest.py path/to/copy-of-workbench.db --tz -300
"""
import argparse
import calendar
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workbench import burndown


def cell(result: dict) -> str:
    typical = result['typical_error']
    if typical is None:
        return f"– ({result['scored']} days scored)"
    late = f", {result['late']} still unfinished" if result['late'] else ''
    return f"{typical:g} / {result['mean_error']:g} ({result['scored']} days{late})"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('database')
    parser.add_argument('--tz', type=int, default=0, help='UTC offset in minutes east of UTC')
    parser.add_argument('--project', default=None)
    parser.add_argument('--days', type=int, default=burndown.REPLAY_DAYS)
    parser.add_argument('--now', default=None, help='replay up to this UTC time (YYYY-MM-DD[THH:MM]); default now')
    parser.add_argument('--days-detail', default=None, metavar='METHOD', help='print every replayed day of METHOD')
    args = parser.parse_args()
    now = time.time()
    if args.now:
        pattern = '%Y-%m-%dT%H:%M' if 'T' in args.now else '%Y-%m-%d'
        now = calendar.timegm(time.strptime(args.now, pattern))
    db = sqlite3.connect(f'file:{args.database}?mode=ro', uri=True)
    try:
        rows = burndown.compare(db, args.project, now, args.tz, args.days)
    finally:
        db.close()
    out = ['| Method | P0-P1: typical / mean error, days | P0-P2: typical / mean error, days |', '|---|---|---|']
    out += [f"| {row['label']}{' (shipped)' if row['key'] == burndown.SHIPPED.key else ''} | "
            f"{cell(row['urgent'])} | {cell(row['wanted'])} |" for row in rows]
    for row in rows:
        if row['key'] != args.days_detail:
            continue
        out += ['', f"{row['label']}, P0-P2:", '| As of | Tickets | Points | Forecast | Actual | Error |',
                '|---|---|---|---|---|---|']
        out += [f"| {r['day']} | {r['tickets']} | {r['points']} | {r['forecast']} | {r['actual']} | "
                f"{r['error']}{' (at least)' if r['late'] else ''} |" for r in row['wanted']['records']]
    sys.stdout.write('\n'.join(out) + '\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
