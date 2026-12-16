# BENCH-164 forecast replay

`scripts/burndown_backtest.py` replays the last 30 days. For each past local midnight, every method in
`burndown.METHODS` forecasts the open work from what was known then (history, sizes and queue), and the forecast is
compared with the day that much work of the same priorities really got finished. "Typical" is the median absolute
error in days; "mean" the mean. When the work has not been finished yet but the forecast day has passed, the error
is counted as a lower bound; when the forecast day is still ahead, the day is not scored.

Workbench's live database was not read (protected project). As in BENCH-153, the stand-in is this repository's git
history: one finished ticket per BENCH number, finished at its last commit on main, created an hour before the first
commit of any ticket numbered at or above it, sized 1-10 from lines changed (outside docs and tests) with 2 in 5
tickets left unsized. Everything is one project, P2 and planned, so P0-P1 has no work to score, and learned sizes,
same-priority speed and startable-only work cannot differ from today's method here. tz = -300, replayed up to
2026-12-16 00:00 local.

| Method | P0-P1: typical / mean error, days | P0-P2: typical / mean error, days |
|---|---|---|
| BENCH-153 (today): simulated futures, one median size (shipped) | – (0 days scored) | 3 / 4.8 (28 days) |
| Points / recency-weighted speed, no simulation | – (0 days scored) | 3.5 / 5.1 (28 days) |
| Simulated, record days capped at the 90th percentile | – (0 days scored) | 3 / 4.8 (28 days) |
| Simulated, record days capped at 3x the median busy day | – (0 days scored) | 3 / 4.8 (28 days) |
| Simulated, sizes learned from similar finished tickets | – (0 days scored) | 3 / 4.8 (28 days) |
| Simulated, speed from the same priorities only | – (0 days scored) | 3 / 4.8 (28 days) |
| Simulated, only work agents can start | – (0 days scored) | 3 / 4.8 (28 days) |
| Simulated, capped (p90), learned sizes, startable work | – (0 days scored) | 3 / 4.8 (28 days) |

BENCH-153 (today): simulated futures, one median size, P0-P2:
| As of | Tickets | Points | Forecast | Actual | Error |
|---|---|---|---|---|---|
| 2026-11-16 | 0 | 0 | None | 2 | None |
| 2026-11-17 | 0 | 0 | None | 1 | None |
| 2026-11-18 | 2 | 3.0 | 3 | 17 | 14 |
| 2026-11-19 | 2 | 3.0 | 3 | 16 | 13 |
| 2026-11-20 | 1 | 1.0 | 2 | 15 | 13 |
| 2026-11-21 | 1 | 1.0 | 2 | 14 | 12 |
| 2026-11-22 | 1 | 1.0 | 2 | 13 | 11 |
| 2026-11-23 | 1 | 1.0 | 3 | 12 | 9 |
| 2026-11-24 | 1 | 1.0 | 3 | 11 | 8 |
| 2026-11-25 | 1 | 1.0 | 3 | 10 | 7 |
| 2026-11-26 | 1 | 1.0 | 3 | 9 | 6 |
| 2026-11-27 | 1 | 1.0 | 3 | 8 | 5 |
| 2026-11-28 | 1 | 1.0 | 4 | 7 | 3 |
| 2026-11-29 | 1 | 1.0 | 4 | 6 | 2 |
| 2026-11-30 | 1 | 1.0 | 4 | 5 | 1 |
| 2026-12-01 | 1 | 1.0 | 4 | 4 | 0 |
| 2026-12-02 | 1 | 1.0 | 4 | 3 | 1 |
| 2026-12-03 | 1 | 1.0 | 5 | 2 | 3 |
| 2026-12-04 | 1 | 1.0 | 5 | 1 | 4 |
| 2026-12-05 | 1 | 1.0 | 4 | 1 | 3 |
| 2026-12-06 | 1 | 1.0 | 3 | 1 | 2 |
| 2026-12-07 | 1 | 1.0 | 2 | 1 | 1 |
| 2026-12-08 | 1 | 1.0 | 2 | 1 | 1 |
| 2026-12-09 | 1 | 1.0 | 2 | 1 | 1 |
| 2026-12-10 | 10 | 28.0 | 7 | 1 | 6 |
| 2026-12-11 | 6 | 27.0 | 5 | 4 | 1 |
| 2026-12-12 | 6 | 27.0 | 5 | 3 | 2 |
| 2026-12-13 | 5 | 19.0 | 4 | 2 | 2 |
| 2026-12-14 | 5 | 19.0 | 4 | 1 | 3 |
| 2026-12-15 | 1 | 9.0 | 2 | 1 | 1 |

Result: nothing beat today's method (typical error 3 days, mean 4.8). The plain average was worse (3.5 / 5.1); every
other variant tied. So the shipped estimator is unchanged (`SHIPPED = TODAY`), the range is not narrowed, and only
the presentation changed: one headline day and date per queue, P0-P1 first, P3 left out and counted, growing queues
without a date, and the safer 85% date in the small print. The dashboard runs the same replay on the live data for
the shipped method and shows the result in the folded method notes ("usually off by about N days").

For the real table, run on a copy of the live database:
`python3 scripts/burndown_backtest.py copy.db --tz <minutes east of UTC>`. If a method beats `today` there, set
`SHIPPED` in `workbench/burndown.py` to it and update the "Also tried" line in `static/dashboard.js`.
