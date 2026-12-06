# Proposal: enforce `record_dispatch` claim/dedupe and decide the slate rule (BENCH-81)

Status: draft for human review. Approval does not authorize implementation;
a separate `planned` ticket is needed for each part that is accepted.

## Executive summary

- The dispatch and slate rules in `docs/agent-loop.md` exist only on paper.
  The server checks nothing beyond "task is not closed", so coordinators
  record dispatches before the worker claims, record the same dispatch two or
  three times, and invent model names. `record_slate` has been used once.
- **Dispatch:** make `record_dispatch` require the worker's active claim
  (`claim_id` + `worker`), allow exactly one dispatch per claim (an identical
  retry returns the existing event), and check `model` against a configured
  allow-list.
- **Slates:** recommend **dropping the slate rule** rather than folding slates
  into `claim`. Keep historical slate events readable in the audit log.

## Key decision summary

| Decision | Recommendation |
| --- | --- |
| What identifies "a claim"? | The event id of the claim episode's start (`claim`, recovery `claim`, `claim_transferred`). Returned as `claim_id`; not a secret. Heartbeats and same-owner resumes keep the same `claim_id`. |
| Dispatches per claim | Exactly one. Planning then implementation is two claims (via `transfer_claim`). |
| Retry of the same dispatch | Idempotent: same claim + same payload returns the existing event with 200. Different payload returns 409 `dispatch_exists`. |
| Model allow-list | Checked-in, non-secret `config/dispatch-models.json`; unknown model → 400 naming the accepted set. Fail closed if the file is missing or invalid. |
| Coordinator label | Same config file carries an allow-list of coordinator labels (fixes "workbench-ticket-loop" vs "Codex Workbench coordinator" drift). |
| Slates | Drop the rule and the `record_slate` write path (option B). Folding into `claim` (option A) adds a new claim gate for a rule nobody uses. |

## Supporting detail

### Evidence (agent-loop audit, 2026-11-18)

- `record_slate`: one audit event ever (BENCH-69 "Self-verification slate").
  Codex session ac7f tracked its slate in its head because the tool was not in
  its MCP session.
- `record_dispatch` arrived 15 s – 2 min *before* the worker's claim on
  INFRA-19, INFRA-18, MAP-4, INFRA-17, BENCH-36, POUR-6, INFRA-21, which
  contradicts agent-loop.md:129-131 ("The worker claims first; only then does
  the coordinator record one actual dispatch").
- Duplicate dispatches: BENCH-40 ×3; INFRA-17, INFRA-18, INFRA-22, BENCH-24 ×2.
  Contradicts agent-loop.md:149 ("each claim has at most one successful worker
  dispatch").
- Invented model names (`gemini-4-hydrogen`) and a drifting coordinator label.
- Root cause in code: `Store.record_dispatch` (`workbench/store.py`) takes no
  claim reference and only rejects terminal tasks; `Store.record_slate`
  accepts any `total_complexity` and `time_budget_hours` and never computes
  either.

### Part 1 — `record_dispatch` requires an active worker claim

**Today there is no claim id.** A claim is the `claim_owner`/`claim_token`/
`claim_until` columns on `tasks`, plus `claim`/`claim_transferred`/
`claim_resumed` events. The token is secret and must never appear in dispatch
metadata, so the dispatch needs a public handle for the claim episode.

**Claim id.** Define `claim_id` as the id of the event that started the
current claim episode:

- `claim` on a ready task (new claim) or on an in-progress task (recovery by a
  different agent) → new episode.
- `claim_transferred` → new episode (new owner, new token).
- `claim_resumed` (same owner after lease expiry) and `heartbeat` → same
  episode; no new dispatch is allowed or needed.
- `release` ends the episode.

`claim`, `transfer_claim` and full task detail return `claim_id` (and only
while the claim is active). It is an event id, already visible in the audit
log, so exposing it does not weaken token fencing.

**New request shape** (MCP `record_dispatch`, `POST /api/tasks/{id}/dispatches`):

```json
{"claim_id": 4812, "worker": "claude-worker-7", "machine": "MBP",
 "coordinator": "workbench-ticket-loop", "model": "claude-sonnet-5-5",
 "phase": "implementation", "effort": "medium"}
```

**Server checks, in the existing single transaction:**

1. Task exists and is not terminal (unchanged).
2. The task has an active claim (`claim_until > now`); otherwise 409
   `not_claimed` or `lease_expired`.
3. `claim_owner == worker`; otherwise 409 `owner_mismatch`. The caller
   (`X-Agent`) may be the coordinator — it does not need the token, and never
   receives one.
4. `claim_id` equals the current episode's start event; otherwise 409
   `stale_claim` (e.g. the claim was transferred or recovered since).
5. `phase` becomes **required** (`planning` | `implementation`).
6. `effort == "medium"` (unchanged).
7. `model` is in the allow-list; `coordinator` is in the coordinator list.
   400 naming the offending field and accepted values, per the existing
   argument-error convention.
8. No existing dispatch for this `claim_id`. If one exists with identical
   metadata, return it (200, retry-safe). Otherwise 409 `dispatch_exists`
   with the existing event id.

**Storage.** Add a small `dispatches` table
(`claim_event_id INTEGER PRIMARY KEY`, `task_id`, `event_id`) so the
one-per-claim rule is a database constraint, not just a read-then-write. The
`dispatch` audit event keeps its current shape plus `claim_id`, `worker`.
Historical dispatch events are untouched and simply lack those fields.

**One dispatch per claim, not per claim + phase.** agent-loop.md:131 says
"one actual dispatch for that claim and phase" while :149 says "each claim
has at most one successful worker dispatch". Recommend the stricter reading:
a separate planning worker and implementation worker are two claims
(coordinator → planner via `transfer_claim`, planner → coordinator, then
coordinator → implementer). That matches "one worker at a time" and keeps the
dedupe rule a simple unique key.

**Ordering with the coordinator flow.** The rule "worker claims first" is now
enforced. Two supported flows:

- *Transfer flow (recommended):* coordinator `claim`s, `transfer_claim`s to
  the worker identity, records the dispatch with the returned `claim_id`, then
  launches the worker with the ticket id and `agent_loop` text.
- *Worker-claims flow:* coordinator launches the worker, waits until task
  detail shows `claim_owner == worker`, reads `claim_id` from task detail,
  then records. If the worker never claims, no dispatch is recorded — which is
  accurate.

**Model allow-list.** `config/dispatch-models.json` (checked in, no secrets):

```json
{"models": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "..."],
 "coordinators": ["workbench-ticket-loop", "bullpen", "..."]}
```

- Loaded at startup; a missing or malformed file fails dispatch recording
  closed with a clear 500/503 message rather than accepting anything.
- `agent_loop` (or a read-only `dispatch_options` field on it) returns the
  lists, so coordinators pick from real names instead of guessing.
- Kevin edits the list; adding a model is a one-line commit and redeploy.
  An environment override (`WORKBENCH_DISPATCH_MODELS`) is optional and not
  recommended initially — one source of truth is easier to audit.
- `model_selection` recommendations on tickets stay free text; only actual
  dispatches are checked.

**Compatibility.** New required arguments (`claim_id`, `worker`) and
required `phase` → bump `MCP_SCHEMA_VERSION` so running adapters tell agents
to reload. Old callers get a 400 naming the missing field. No warn period is
proposed: the current data is not trustworthy, and the failure mode is a
missing audit row, not blocked work.

**Out of scope.** No change to how claims are granted, how tokens are fenced,
or who may claim. Workbench still does not launch agents.

### Part 2 — slates: fold into `claim` vs drop

**Option A — keep slates, fold into claim.**

- New `create_slate(task_ids)`: server computes `window_start = now`,
  `window_end = now + configured hours (3)`, and `points = sum(complexity)`.
  Rejects tasks with null complexity, rejects > 10 points unless a P0 is in
  the slate, rejects overlapping open slates for the same actor.
- `claim(..., slate_id)`: rejects if the task is not in the slate or the
  window has closed. Either `slate_id` is required on every claim (strong) or
  optional (no better than today).
- Costs: a new gate on the claim path — the most safety-sensitive code in
  Workbench — with new edge cases (window closes mid-task, recovery claims of
  another agent's slated task, P0 arrives after the slate is set, Bullpen and
  Codex coordinators each needing slates). Every task needs a calibrated
  complexity first; many have none. Two MCP schema changes.
- Benefit: the 10-point / 3-hour budget becomes real.

**Option B — drop the slate rule (recommended).**

- Remove the "Capacity budgeting and slate planning" section and the slate
  clause of the idle rule from `agent-loop.md`.
- Remove the `record_slate` MCP tool and make `POST /api/slates` return 410
  Gone with a pointer to the doc. Keep `event_type=slate` in the audit filter
  so the one historical event stays visible.
- Keep what already works: priority-first ordering, one worker per
  coordinator, the idle/back-off rule, and per-ticket `complexity` as a
  planning hint.
- Costs: lose a pacing budget that was never applied. If pacing is wanted
  later, it belongs in the coordinator (Bullpen already paces its own queue),
  not in Workbench's claim path.

**Recommendation: B.** The rule had one use in its lifetime, its throttling
effect is already provided by "one worker at a time" plus the idle rule, and
enforcing it would add a claim gate with real failure modes for no observed
benefit. Dropping it also removes a tool that agents report missing, which
currently produces in-head bookkeeping that nobody can audit.

If Kevin prefers A, implement it with `slate_id` **optional** first and audit
compliance for a week before making it required, and treat the claim-path
change as a protected change needing Kevin's review.

### Part 3 — `docs/agent-loop.md` changes

Line numbers refer to the file at the time of writing.

1. **:111** "Record a dispatch for the recovery claim as for any other
   claim." → add: "A recovery claim by a different agent starts a new claim
   episode with its own `claim_id`; a same-owner resume does not."
2. **:128-131** Replace "The worker claims first; only then does the
   coordinator record one actual dispatch for that claim and phase." with:
   "The worker holds the claim before the dispatch is recorded — preferably
   the coordinator claims and `transfer_claim`s to the worker identity. Then
   call `record_dispatch` once with the `claim_id` and `worker` from that
   claim, `phase`, a model from `agent_loop`'s allow-list, and the
   coordinator's registered label. The server rejects dispatches without the
   worker's active claim and a second dispatch for the same claim; an
   identical retry is safe."
3. **:134-136** "Choose from models actually available." → "Choose from the
   configured model allow-list (returned by `agent_loop`); never invent model
   names."
4. **:146-149** Replace the last sentence with: "Planning and implementation
   are sequential and use separate claims (hand the claim back and forth with
   `transfer_claim`); each claim has exactly one dispatch."
5. **:151-159** (option B) Delete the "Capacity budgeting and slate planning"
   section. Move the one durable line — "sort eligible ready tickets by
   priority first (P0 > P1 > P2 > P3)" — into "Dispatch and model selection".
   (Option A instead: rewrite it around `create_slate` and `claim(slate_id)`
   with server-computed window and points.)
6. **:190-191** Idle rule: drop "or your slate for the window is full"
   (option B).

Related, outside `agent-loop.md`, for the implementation ticket:
`docs/agents.md` dispatch section (:186-199) — new fields, the "does not
claim" sentence becomes "requires the worker's active claim"; `record_dispatch`
and `record_slate` tool descriptions in `workbench/mcp.py`;
`MCP_SCHEMA_VERSION` bump; the Codex `workbench-ticket-loop` skill and
coordinator prompts that record dispatches at launch time.

### Risks

- Coordinators that record at launch time will start getting 409s until they
  move to the transfer flow. Mitigation: clear error codes and the schema bump
  prompt to reload.
- An allow-list that lags new model releases blocks dispatch recording, not
  work. Mitigation: fail with the accepted list so the fix is obvious.
- Dropping slates loses nothing observed in practice; the decision is easy to
  revisit because historical events are kept.
