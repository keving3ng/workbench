# BENCH-203 forecast: record days left out of the speed

The burndown speed (`workbench/burndown.py`) now leaves out record days: a past day that finished more than
`OUTLIER_MULTIPLE` (4) times the tickets of the median busy day in the 42-day history, once there are at least
`OUTLIER_MIN_DAYS` (5) busy days. Tickets finished on a flagged day are dropped from both sides of the speed (finished
work and new arrivals), as bulk closes already are, and the day is not sampled by the simulation. Everything else on
the dashboard (throughput, done totals, best day, six-month grid) still counts them, and the forecast note names them:
`burndown.speed.outlier_days` = `[{day, tickets}]`, `burndown.method.outlier_multiple`.

The replay backtest (`scripts/burndown_backtest.py DB --tz N [--now DATE]`, BENCH-164) now has a column for each
method with outlier days kept, so the typical error with and without the filter sits side by side.
`burndown.Method(keep_outliers=True)` turns the filter off for one method.

## Replay on the git-history stand-in

Workbench's live database was not read (protected project). As in BENCH-164 and BENCH-202 the stand-in is this
repository's git history up to origin/main (122 BENCH tickets): one finished P2 ticket per BENCH number, finished at its
last commit, created an hour before the first commit of any ticket numbered at or above it, claimed 30 minutes before
its first commit, sized 1-10 from lines changed outside docs and tests (one point per 150 lines) with 2 in 5 left
unsized. tz = -300, replayed up to 2026-12-19 00:00 local. The stand-in also has a 9-10 December burst (14 and 22
tickets against a median busy day of 4); at 4x the filter flags 10 December (22) and 18 December (17).

| Method | P0-P1: typical / mean error, days | P0-P2: typical / mean error, days | P0-P2 with outlier days kept |
|---|---|---|---|
| BENCH-153 (today): simulated futures, one median size (shipped) | – (0 days scored) | 3.5 / 5.2 (30 days) | 2.5 / 4.4 (30 days) |
| Simulated, sized by recorded agent turns (complexity until calibrated) | – (0 days scored) | 3.5 / 5.2 (30 days) | 2.5 / 4.4 (30 days) |
| Simulated, every ticket counts as one | – (0 days scored) | 3 / 4.7 (30 days) | 2.5 / 4.3 (30 days) |
| Points / recency-weighted speed, no simulation | – (0 days scored) | 4.5 / 5.3 (30 days) | 2 / 4.4 (30 days) |
| Simulated, record days capped at the 90th percentile | – (0 days scored) | 3.5 / 5.3 (30 days) | 2.5 / 4.4 (30 days) |
| Simulated, record days capped at 3x the median busy day | – (0 days scored) | 3.5 / 5.3 (30 days) | 3 / 4.5 (30 days) |
| Simulated, sizes learned from similar finished tickets | – (0 days scored) | 3.5 / 5.2 (30 days) | 2.5 / 4.4 (30 days) |
| Simulated, speed from the same priorities only | – (0 days scored) | 3.5 / 5.2 (30 days) | 2.5 / 4.4 (30 days) |
| Simulated, only work agents can start | – (0 days scored) | 3.5 / 5.2 (30 days) | 2.5 / 4.4 (30 days) |
| Simulated, capped (p90), learned sizes, startable work | – (0 days scored) | 3.5 / 5.3 (30 days) | 2.5 / 4.4 (30 days) |

Outlier days: more than 4x the median busy day's finished tickets, once there are 5 busy days; left out of the speed unless kept.

Unit the dashboard picks (smallest P0-P2 typical error): count

P0-P2 typical error of the shipped method by multiple (complexity / count unit; "off" = outlier days kept):

| Multiple | 3x | 4x | 5x | 6x | 8x | off |
|---|---|---|---|---|---|---|
| Complexity | 4 | 3.5 | 3.5 | 3.5 | 2.5 | 2.5 |
| Count | 4 | 3 | 3 | 3 | 2.5 | 2.5 |

Result: on this stand-in the filter makes the forecast worse (typical error 3 days against 2.5 without it). Its busy days
recur (12, 12, 14, 17, 22 tickets in five weeks), so they are part of the real pace rather than one-offs, and leaving
them out makes the forecast too slow. The stand-in tops out near 5.5x its median busy day; the live 9-10 December
sprint (about 150 and 200 against under 50) is a larger jump, which the stand-in cannot reproduce. 4x was chosen over
3x because it flags fewer recurring busy days (3x scored 4 days typical error here) while still catching a day 4+ times
the usual. Run the backtest on the live database to decide: if "P0-P2 with outlier days kept" has the smaller typical
error there too, raise `OUTLIER_MULTIPLE` or let the dashboard pick filter on/off by replay the way it picks the unit.
