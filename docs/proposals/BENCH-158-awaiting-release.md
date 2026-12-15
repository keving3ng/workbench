# Proposal: a state for work that is merged but not live yet (BENCH-158)

Status: for human review. Approval does not start implementation.

## Executive summary

- Today, merged-not-live work is `blocked` with cause `dependency`, owner `agent` and the action text `ships with next self-deploy`. Workbench cannot tell it apart from stuck work, except by matching that text.
- It is also hit by an active bug. BENCH-157 gives every agent-owned block with no `task_id` a 24-hour `check_after`, and that includes release waits. So the sweep moves them back to `ready`, Bullpen runs them again, and they come back blocked. After three rounds they are flagged "keeps coming back".
- **Recommendation: (b), a new blocker cause, `release`.** Claims, the status set and the board columns stay the same. Bullpen changes a constant and a check.

## Key decision summary

| | (a) status `awaiting_release` | (b) blocker cause `release` | (c) filter on Blocked page |
| --- | --- | --- | --- |
| Bullpen release job | Matches the status, not the action text | Matches the cause, not the action text | Unchanged (still matches text) |
| Claim rules | New non-claimable state; added to release targets and review exits | Unchanged (blocked stays unclaimable) | Unchanged |
| Sweep (BENCH-157) | Not affected (not `blocked`) | Skips `release` blocks | Still reopens them unless it also matches the text |
| MCP schemas | Status enums, `to_status`, tool text; schema bump | Cause enum gains one value; schema bump | None |
| Board | New status card, tab, label, sort order and filter | New "Waiting for release" section on the Blocked page | Same section, found by matching text |
| Burndown | New queue; leaves "blocked" | `blocked_release` split out of `blocked_other` | Mixed unless burndown also matches the text |
| Migration | Rewrite statuses; old adapters see an unknown status | Rewrite matching blockers' cause | None |
| Size | ~15 places | ~8 places | 1–2 |

(a) is cleanest but touches every status list and client. (c) is cheap but keeps the reopen bug, the wrong burndown, and ties Workbench to Bullpen's wording. (b) fixes both at about half the cost of (a). Under (b) a release wait is still `blocked`, so it stays unclaimable and the Blocked count is unchanged.

## Supporting detail

### Every place that reads `blocked` for this purpose

Workbench (main 19fc6df):

- `workbench/blockers.py:9`: `CAUSES`. Release waits borrow `dependency`.
- `workbench/blockers.py:79`: the default 24 h `check_after` for agent-owned blocks with no `task_id`. This catches release waits.
- `workbench/store.py:3314`: `expire_blocks` reopens them (the bug).
- `workbench/store.py:1641`: `record_blocking_dependency`. Release waits pass through because they have no `task_id`.
- `workbench/store.py:2713`: `release_dependants` (cause `dependency`). Release waits are not readied because they have no dependency rows.
- `workbench/store.py:2421`: withdrawing from review to `blocked`, the path taken by the 46 withdrawals.
- `workbench/store.py:2921`: the `parked_by` exception that lets a blocked ticket be claimed.
- `workbench/review_reasons.py:38`: the review-exit text, "merged but not live yet: … cause dependency … owner agent".
- `workbench/mcp_tools.py:20`: blocker `cause` enum. `:120`: status enum. `:371`: `update_task` text, "owner agent while awaiting release". `:492`: release `to_status`.
- `docs/agents.md:122`: exit 2, "Merged, not live yet".
- `workbench/dashboard.py:186`: `blocked_by_owner`, where these are counted as `agent`.
- `workbench/burndown.py:318`: the blocked queue split, where they land in `blocked_other`.
- `workbench/static/blockedsections.js:22`: `sectionKey`, which shows them under "Other".

Bullpen (`origin/main` 5360099):

- `src/coordinator/finalize.ts:55-59`: `AWAITING_RELEASE_ACTION`, its resolution and cause `dependency`.
- `src/coordinator/finalize.ts:102`, `:122-123`, `:131`: build the blocked patch.
- `src/coordinator/prompt.ts:71`, `:87`: tell workers to report `blocked`, with `blocker_cause: dependency` on exit 4.
- `src/release/close.ts:12-15`, `:67-71`, `:78`: `waitsOnRelease`, the only test the release job uses before closing a ticket.
- `src/clients/workbench.ts:68`, `:319-320`: parse `resolution.action` only for that test.

## Draft implementation tickets (not filed)

1. **WORKBENCH: blocker cause `release`.** Add it to `CAUSES` and the MCP enum (schema 21). Require owner `agent`, with no default `check_after`. `expire_blocks` skips it. Update the review-exit text and `docs/agents.md`. Add a migration that rewrites blocked tickets whose action is `ships with next self-deploy` to cause `release`, with an audit event. Acceptance: a regression test (BENCH-158) shows a release wait is not reopened after 24 h.
2. **WORKBENCH: show and count release waits.** Add a "Waiting for release" section to the Blocked page, a `release` owner bucket on the dashboard, and a `blocked_release` burndown queue. Acceptance: release waits no longer appear in `blocked_other`.
3. **BULLPEN: send and match cause `release`.** In `finalize.ts`, send cause `release` instead of `dependency`. In `close.ts`, match on the cause, and keep matching the old action text for one release. Change the prompt from exit 4 to `blocker_cause: release`. Depends on ticket 1 being live.
4. **BULLPEN: drop the action-text fallback** once no open ticket carries it.
