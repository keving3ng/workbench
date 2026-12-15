# BENCH-153 burndown backtest

`scripts/burndown_backtest.py` projects from an earlier date using only the history known then, and compares the
projection with what really happened. Workbench's live database was not read (protected project). The run below
uses this repository's real git history instead: one finished ticket per BENCH number, finished at its last commit
on main, claimed 30 minutes before its first commit, and existing no later than an hour before the first commit of
any ticket numbered at or above it. That makes the queue a lower bound, and every ticket is 1 estimated point
(git has no complexity). tz = UTC.

| As of (00:00) | Open queue | Projected days (50% / 85%) | Likely / 85% date | Actual days to do that much work | Days until that queue was cleared |
|---|---|---|---|---|---|
| 2026-11-14 | 8 | 8 / 17 | Nov 21 / Nov 30 | 2 | 2 |
| 2026-12-04 | 1 | 5 / 14 | Dec 8 / Dec 17 | 1 | 3 |
| 2026-12-07 | 3 | 5 / 12 | Dec 11 / Dec 18 | 1 | 4 |
| 2026-12-09 | 1 | 2 / 6 | Dec 10 / Dec 14 | 1 | 2 |
| 2026-12-11 | 6 | 4 / 8 | Dec 14 / Dec 18 | 4 | 5 |

Reading: the real finish was always at or before the 85% date, so the range never undershot. It ran pessimistic
after long idle stretches (late November), because idle days are resampled as real days, and closer to reality
once recent history was busy (Dec 11: 4 projected, 4 actual). Run it on a copy of the live database with
`python3 scripts/burndown_backtest.py copy.db 2026-12-01 2026-12-08 --tz <minutes east of UTC>`.
