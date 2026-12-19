# BENCH-202 forecast units: complexity, usage or count

The burndown forecast can now size work in three units, selectable with `GET /api/dashboard?unit=complexity|usage|count`
(or `burndown.build(..., method=burndown.BY_UNIT[unit])`):

- `complexity`: each ticket's complexity points, as before (BENCH-153).
- `usage`: agent turns recorded per ticket in the agent run rows (`POST /api/agent-runs`, summed by `task_id`). Finished
  tickets with recorded turns use them; every other ticket is its complexity size times the turns per complexity point
  of those measured tickets. Until at least 3 finished tickets have turns, usage falls back to complexity and is not
  scored. When BULLPEN-219 writes token or usage-limit rows, point `attach_usage` in `workbench/burndown.py` at them.
- `count`: every ticket is one.

Without `unit`, the dashboard replays the last 30 days once per unit (BENCH-164 replay, P0-P2 queue) and uses the unit
with the smallest typical (median) error; ties keep complexity, then usage. The per-unit errors are in
`burndown.method.unit_errors` and in the folded "How this is worked out" notes.

## Replay on the git-history stand-in

Workbench's live database was not read (protected project). As in BENCH-164 the stand-in is this repository's git
history up to origin/main: one finished P2 ticket per BENCH number, finished at its last commit, created an hour before
the first commit of any ticket numbered at or above it, claimed 30 minutes before its first commit, sized 1-10 from
lines changed outside docs and tests with 2 in 5 left unsized. Git has no usage data, so usage is not measured here.
tz = -300, replayed up to 2026-12-19 00:00 local.

| Method | P0-P1: typical / mean error, days | P0-P2: typical / mean error, days |
|---|---|---|
| BENCH-153 (today): simulated futures, one median size (shipped) | – (0 days scored) | 3 / 4.4 (30 days) |
| Simulated, sized by recorded agent turns (complexity until calibrated) | – (0 days scored) | 3 / 4.4 (30 days) |
| Simulated, every ticket counts as one | – (0 days scored) | 2.5 / 4.3 (30 days) |
| Points / recency-weighted speed, no simulation | – (0 days scored) | 2 / 4.3 (30 days) |
| Simulated, record days capped at the 90th percentile | – (0 days scored) | 3 / 4.4 (30 days) |
| Simulated, record days capped at 3x the median busy day | – (0 days scored) | 3 / 4.4 (30 days) |
| Simulated, sizes learned from similar finished tickets | – (0 days scored) | 3 / 4.4 (30 days) |
| Simulated, speed from the same priorities only | – (0 days scored) | 3 / 4.4 (30 days) |
| Simulated, only work agents can start | – (0 days scored) | 3 / 4.4 (30 days) |
| Simulated, capped (p90), learned sizes, startable work | – (0 days scored) | 3 / 4.4 (30 days) |

Unit the dashboard picks (smallest P0-P2 typical error): count

Result: counting tickets (typical error 2.5 days, mean 4.3) beat complexity points (3 / 4.4) on this stand-in, so on
data like this the dashboard picks `count`. Usage could not be scored without usage rows; once three or more
finished tickets carry recorded turns, the live replay scores it on every dashboard build and switches to it when it is
the most accurate. The plain average ("no simulation") scored 2 here; choosing a different estimator is outside this
ticket and left as a follow-up.

For the real table, run on a copy of the live database:
`python3 scripts/burndown_backtest.py copy.db --tz <minutes east of UTC>`.
