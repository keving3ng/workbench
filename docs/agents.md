# Agent access and workflow

Workbench is the task record. Keg is the infrastructure authority. Repository files and project instructions are the implementation authority. Agents work when started; Workbench never starts a coding process.

## Connect

For MCP clients, adapt `mcp.example.json` to the client's configuration format. The adapter is launched locally with Python and connects to Workbench over its API. It needs no installed dependencies. It implements the MCP stdio handshake protocol through version `2025-11-25`; clients must support that protocol family or downgrade to it. It is not a hosted HTTP MCP endpoint.

For agents with shell access, use the CLI from any working directory:

```sh
export WORKBENCH_URL=http://127.0.0.1:8402
export WORKBENCH_AGENT=codex-mac   # stable per client: codex-<host>, antigravity-<host>, claude-<host>; workers: <client>-<host>-w<n>
python3 /path/to/workbench/scripts/wb.py GET /api/projects
```

Set `WORKBENCH_URL` and `WORKBENCH_AGENT`. Writes are attributed from your agent token (see [Authentication](#authentication-bench-85)); put it in `~/.config/workbench/tokens/<WORKBENCH_AGENT>` or point `WORKBENCH_TOKEN_FILE` at it.

The read-only MCP tool `agent_loop` returns the repository-maintained [agent-ticket loop](agent-loop.md). It is the single normative loop: other instruction files (this one, `config/agent-instructions.md`, the Codex `workbench-ticket-loop` skill, workspace CLAUDE.md/AGENTS.md) only point to it and add client-specific notes. Call it for the current workflow; it is local to the stdio adapter and does not issue an HTTP request. Other MCP tools expose Workbench project, task, claim, document, and audit operations over the API.

MCP argument names (BENCH-191): each concept has one documented name. The record a tool acts on is `id` (the task for `task`, `claim`, `comment`, `heartbeat`, `release` and the other per-task tools; the project for `project_context`), a project filter is `project_id`, a text search is `q`, and an optimistic check is `version`. The adapter also accepts `task_id` for `id`, `query` for `q`, `project` for `project_id`, `project` or `project_id` for `id` on `project_context`, and `expected_version` for `version`, but only on tools whose schema lacks the alias as a real argument (`save_document` and `save_artifact` keep their own `task_id`). When the canonical name is also given, the alias is reported as unknown and the error names the argument to use, for example `unknown argument(s) query (use q)`.

## Instructions for any agent

Copy or link this paragraph in the workspace's agent instructions after connecting the tool:

> Use Workbench for explicitly requested coding work and task coordination. Resolve the canonical project with `projects` before filing tickets. Capture each actionable request with context, acceptance criteria, priority, dependencies, and `work_type`: `planned`, `experimental`, `research`, or `proposal`. Requests to investigate or prepare a proposal are preparation work; publish a document and submit it for human review. Do not infer permission to implement from a request to propose, or from document approval. New tickets start in `ready`; use `needs_spec` only if an agent would have to guess what to build or what done looks like. When asked to work, claim the task atomically before editing code. Read its project instructions and resolve a checkout for the current machine; never assume the NAS has access to Mac paths. Renew the claim during work, check ticket replies at checkpoints, and stop changing the task if ownership is lost. Post blockers, questions, handoffs, and evidence on the ticket. Leave work through one of four exits: `done` with proof; `blocked` with owner `agent` while merged work awaits release; `blocked` with owner `user` and exact step-by-step `user_action` when Kevin's hands are needed; `review` only with `review_reason` `decision`, `security_close` or `proposal_review`. The user's standing instruction is that runtime implementation tickets reach their live service before they are marked `done`; local verification is intermediate. The user has authorized release by default, so do not ask for per-ticket deployment approval. Follow the service's recorded owner and catalog policy, use Keg/CI/the documented host route, and record immutable image, job, release, URL and health evidence. Never include unrelated dirty work or discard/stash user edits to force a release. Keep the ticket in progress until healthy live evidence exists, or blocked with an infrastructure dependency and handoff. Research, proposals and documentation-only tasks can complete locally with deployment marked not applicable.

## File work

Create a ticket using a stable key for a request you might retry. Reusing an `idempotency_key` returns the original ticket; use a new key for a different request.

```sh
python3 scripts/wb.py POST /api/tasks '{
  "project_id": "map",
  "title": "Cache saved cafes for offline use",
  "description": "Inspect the current PWA implementation first. Preserve local changes. Cache saved cafes and show a clear offline state.",
  "acceptance": "Previously saved cafes open offline. Unsaved data has a readable fallback. Record validation performed.",
  "status": "ready",
  "priority": 2,
  "labels": ["offline"],
  "depends_on": [],
  "idempotency_key": "offline-cafes-request-001"
}'
```

### Choosing a status

- `ready` is the default when `status` is omitted. Bullpen auto-dispatches ready tickets in the projects it manages.
- `needs_spec`: an agent would have to guess what to build or what done looks like. Never handed out by the ready queue, `claim` or `next_task`. Write the spec, then move it to `ready`.
- `blocked` with a structured blocker: waiting on a decision, a human step or something external.
- `waiting_for_results` with a `waiting` object (BENCH-198): an experiment or long-running measurement that is running, not blocked. See below.
- Wanted but not now is priority P3, not a status.
- A ticket with `source.external: true` (text from outside the owner's own tools) defaults to `needs_spec`, so unreviewed text is not dispatched. An explicit `status` still wins.

`needs_spec` replaced `backlog` (BENCH-91). Every start renames stored `backlog` rows, increments their version and records `status_migrated` audit events. `backlog` is still accepted as an input alias on create, batch create, update and the `status` list filter; responses only contain `needs_spec`. Remove the alias (`workbench/statuses.py`) once Bullpen and older MCP adapters no longer send it.

CLI bodies may also be read from a JSON file using `@/absolute/path/body.json`. Priority uses four levels: **P0** (`0`) for exceptional critical/urgent work, **P1** (`1`) for high priority, **P2** (`2`, the default) for normal work, and **P3** (`3`) for low/deferred work. Most ordinary tickets belong at P1 or P2. Within a level, tickets are ordered by score = impact (1, 2, 3) × confidence (50, 80, 100 percent) ÷ complexity; set all three to score a ticket, and unscored tickets follow scored ones, oldest first. Score never changes the priority level. Task IDs look like `MAP-1`; project keys are lowercase.

Schema 5 migrates stored priorities once: old Urgent `0` → P0, High `1` → P1, Medium `2` and Normal `3` → P2, Low `4` → P3. Migration retains original task timestamps and claims, increments the version of changed tickets, and records `priority_migrated` audit events. Fetch the current ticket version after an upgrade. Frozen onboarding snapshots are not migrated.

New API/MCP requests use canonical `priority` values `0`–`3`. An older caller that still produces the five-level scale can send `legacy_priority` (`0`–`4`) instead; it maps to `0,1,2,2,3` before validation and storage. Never send both fields. In particular, canonical `priority: 3` means P3; use `legacy_priority: 3` to preserve the former Normal meaning (P2). Values outside the canonical range are rejected rather than silently reinterpreted. Update existing integrations before switching their request format; historical event bodies retain their original values. A rollback to an older application requires restoring a pre-upgrade database backup because the numeric meaning changed.

### Agent model recommendations

Task create and update accept an optional `model_selection` object:

```json
{"complexity":"moderate","separate_plan":true,"planning_model":"gpt-6-astra","implementation_model":"gpt-6-sol","rationale":"Plan the API/UI contract first; implementation is bounded after that handoff."}
```

`complexity` is `bounded`, `moderate`, `complex`, or null. `separate_plan` is true, false, or null. Model IDs and rationale are optional text; the available model catalog is chosen by the coordinator at dispatch time. A false `separate_plan` requires `planning_model` to be unset. Omit `model_selection` in PATCH to preserve it; send null to clear it. Existing tickets return null. These fields record recommendations, while dispatch audit entries record which model actually ran. Reasoning effort on every dispatch remains `medium`.

## Group larger work

Create a milestone for a larger outcome, then assign tickets with `milestone_id`. Milestone IDs use the project's key, such as `MAP-M1`. Omit `project_id` to create a workspace-level initiative for work that spans projects or has no project yet; its ID is `I-M1`, `I-M2`, and so on, its `project_id` is null and its `scope` is `workspace`. Tickets from any project can join an initiative, and each joining project is added to its `project_ids`. `GET /api/milestones` without a filter lists every milestone and initiative; `project_id=...` lists those that include the project, and `scope=workspace` or `scope=project` narrows by ownership. Updates require the current `version`; creation supports a stable `idempotency_key`. MCP exposes `milestones`, `milestone`, and `save_milestone`.

```sh
python3 scripts/wb.py POST /api/milestones '{"project_id":"map","title":"Offline support","outcome":"Saved cafes remain usable without a connection","status":"planned","idempotency_key":"offline-support-milestone"}'
python3 scripts/wb.py POST /api/tasks '{"project_id":"map","title":"Offline cafe experience","milestone_id":"MAP-M1","status":"needs_spec"}'
python3 scripts/wb.py POST /api/milestones '{"title":"Convert workflows from md to html","idempotency_key":"md-to-html-initiative"}'
python3 scripts/wb.py POST /api/tasks '{"project_id":"map","title":"Cache cafe records","parent_id":"MAP-1","status":"ready","acceptance":"Previously saved cafes can be read offline"}'
```

An unknown `project_id` on any project-filtered list, search or claim returns 404 `project_not_found` naming the closest match, for example `Project "workbnch" not found; did you mean "bench" (Workbench)?`. An empty list therefore means the project exists and nothing matched. `project_context` and `create_task` also resolve a project name or repository name (case-insensitive, for example `workbench` for `bench`) when exactly one project matches; when several match, the 404 lists their ids in `candidates` (BENCH-194).

Use actual returned IDs. `parent_id` and `milestone_id` accept an ID or null; null removes the explicit link. A child with no explicit milestone inherits its nearest ancestor's milestone. Parent/child links stay within one project; project milestone membership stays within the milestone's `project_ids`, while workspace initiatives accept any project. Dependencies may cross projects and remain separate from grouping. Do not make a child depend on its parent: the parent already waits for its descendants to finish. Combined completion cycles are rejected transactionally. A blocked ticket also waits on the ticket its `blocker.resolution.task_id` names (any cause), so a create, batch, update or release that closes a loop through `depends_on`, `blocked_by` or resolution links is refused with 409, `code` `dependency_cycle` and the loop in `cycle` (BENCH-174).

Task summaries include `parent_id`, `milestone_id`, `effective_milestone_id`, `child_ids`, and `subtask_progress`. Task detail also includes its parent, direct children, and effective milestone. Lists accept `parent_id`, `milestone_id` (including inherited membership), and `roots_only=true`. Milestone detail includes its tickets and progress: `total_tickets`, `work_items`, `done`, `cancelled`, `remaining`, `percent`, and `by_status`. Progress counts every ticket in scope, parents included, since a parent has its own work after its children (BENCH-228). The scope is every ticket whose effective milestone is this one. Tickets with no milestone count towards none, so one ticket is never counted in two milestones (BENCH-332). `remaining` is in-scope tickets minus done and cancelled; `percent` is done over in-scope tickets minus cancelled; empty/all-cancelled scopes report 0%. Task `subtask_progress` counts every descendant the same way.

Milestone list items, milestone detail and the export also carry a read-only `summary` over the same in-scope tickets (BENCH-241); the milestone card and the milestone dialog both render it. Each ticket counts once. `done` over `counted` (in-scope minus cancelled) gives `percent`; `cancelled` and `open` are separate. Every open ticket has exactly one state in `states` (they sum to `open`): `running` (an unexpired claim), `executable` (Ready, unclaimed, no open dependency, subticket or blocker ticket, no dispatch hold, project active, so Ready alone is not enough), `waiting_on_dependencies`, `blocked` (agent-owned blocker, dispatch hold, paused project, needs spec, or a dependency loop), `awaiting_release` (finished work that only waits for a release, with no `next_action`; BENCH-441), `awaiting_human` (status review, or blocked with a `user`/`shared` resolution owner) and `unknown` (in progress without a live claim, a dependency on a missing ticket, or an unknown status). `member_states` lists each open ticket's state and every evidence flag; `flags` counts flags and may exceed `open`, and `overlapping` counts tickets with more than one flag. `decisions_for_kevin` counts only review tickets with a review reason; `actions_for_kevin` counts user-owned blockers; a dispatch hold or an unstarted Ready ticket is neither. Unfinished tickets outside the milestone that members wait on are listed in `external_blockers`, never counted as members. `cycles` names members in a dependency loop. `next_action` (and the top five in `next_actions`) ranks steps by `urgency` (the best priority among the step and everything it frees) and then `impact` (distinct in-scope tickets it frees, transitively, counted once even with loops or diamonds); steps in paused projects are left out and counted in `hidden_actions` unless `include_paused=true` or a `project_id` filter is sent. `freshness` gives `as_of`, `latest_change_at` and `changes_by` (the next claim expiry or blocker check time); `partial` and `missing` report dependencies on tickets that no longer exist; `evidence.preflight` carries Bullpen preflight evidence (BENCH-243, below). One list request loads the task graph once for every milestone.

### Bullpen preflight evidence (BENCH-243)

A ticket counts as `executable` only with positive, current evidence from the Bullpen runner. Workbench never starts a check: Bullpen posts results, and reading a milestone only reads them.

- `POST /api/preflight` (any token with ordinary write access) takes `{runner?: "bullpen", checked_at?, ttl_seconds? (default 21600), next_check_seconds? (default 3600), results: [{task_id, task_version, outcome: "executable"|"refused"|"unsupported", reasons?: [{code, owner?, message?}]}]}`. `task_version` is the ticket `version` that was checked. Reason codes: `permission`, `infrastructure`, `scope`, `dependency`, `held`, `missing_project`, `unsupported`, `other`; a refusal needs at least one. Messages are cut to 200 characters and replaced when they look like configuration (key=value secrets, credentialed URLs, key files, long tokens), so send the reason, not the config. A result older than the stored one for the same ticket is not recorded (`reason: newer_result_stored`); each post also beats the `preflight:<runner>` heartbeat. Send `checked_at` as the time the check started: a result that started before the latest matching invalidation is stored as stale (`current: false`), however late it arrives. A `checked_at` ahead of the Workbench clock counts as now.
- `POST /api/preflight/invalidate` takes `{cause: "permission"|"infrastructure"|"scope"|"dependency"}` plus exactly one of `project_id`, `task_ids` or `all: true`, and marks matching results stale, including later posts of checks that started earlier. Send it when Bullpen permissions or infrastructure change.
- A result is stale when it was invalidated, its `task_version` is not the ticket's current version (ticket edits, scope moves), the ticket's dependency list changed since the check, or it expired. A ticket Workbench would otherwise call `executable` takes the state `executable` (current positive result), `stale_evidence`, `omitted` (never checked), `unsupported`, or `blocked` (refused, next action `clear_preflight` for the reason's owner). Held, paused and waiting tickets keep their Workbench state whatever Bullpen says.
- `summary.evidence.preflight` gives `runner` (`status` `online`, `offline` once the runner misses its next check by five minutes, or `never`; `last_check_at`; `next_check_due`), `counts` (`executable`, `stale`, `omitted`, `unsupported`, `refused`), `last_check_at`, and up to 20 `items` (`id`, `title`, `verdict`, `cause`, `owner`, `reasons`, `checked_at`) with `more_items`. When the runner is offline the list and milestone page still render from the last results and say so. Open views refresh when a result is posted, invalidated or expires, and when the runner goes offline or comes back.

### Initiative dispatch holds (BENCH-234)

A milestone or initiative saved with `dispatch_hold: true` holds its work while its `status` is `planned`. Every ticket whose effective milestone is held (assigned directly or inherited from a parent) leaves `ready-queue`, `next_task` and claim-next, and a direct `claim` or a `dispatch` event with outcome `started` returns 409 with `code` `initiative_hold` plus `initiative_id`, `reason` and `remedy`. Task detail carries the same object in `dispatch_hold` (null when the ticket may start); milestones show `dispatch_hold` and `dispatch_hold_active`. The check runs inside the claim transaction, so a stale queue or a hold saved while a claim is in flight cannot start held work. Held tickets keep their status, dependencies and milestone membership and stay visible in lists and milestone detail; dependency releases still happen and the released ticket waits for the hold. Running work is not cancelled: its owner can heartbeat, resume its own expired claim, release, submit and complete. P0 tickets are exempt so emergencies stay expedited; dependencies, project pauses and authentication still apply to them. Only Kevin (a human session) can lift a hold, by moving the milestone out of `planned` or clearing `dispatch_hold`; agents may set one. Milestones without the flag behave as before.

### Major factory initiative slots (BENCH-235)

A major factory initiative is sustained, coordinated multi-ticket factory work. It is a milestone saved with `major_initiative: true`, which needs `work_category: factory`. Product milestones and small independent fixes (including factory-category milestones without the flag) are ordinary milestones and take no slot. At most two major initiatives can be `active` at once. The limit is checked inside the write transaction on create, update and activation, and a database trigger refuses a third even outside `save_milestone`, so concurrent activations cannot overfill it. A refused change returns 409 with `code` `initiative_limit`, `active` (the initiatives holding the slots) and a `remedy`. Only Kevin (a human session) designates or clears the flag and moves an initiative into `active`. To rotate, Kevin pauses one (status `planned` with `dispatch_hold: true`) and activates another, or sends `swap_with: <active ID>` with the activation to pause it in the same audited change: the paused initiative gets a `milestone_updated` event with `paused_for`, the activated one carries `swapped_out`. Saves of a major initiative return `initiative_slots` `{limit, active, free}`. Nothing is promoted or paused automatically.

Priority deferrals live in `initiative_deferrals`. When Kevin activates an initiative, each pending deferral of a ticket still under it gets its prior priority back only if its priority is unchanged since the deferral (same value and no `updated` event that set `priority`); otherwise it is kept and reported. The save response and the `milestone_updated` event list `priorities.restored` and `priorities.kept`, and each restored ticket gets an `updated` event with `priority_from`. A one-off migration (`BENCH-235-major-initiatives`) applies Kevin's decisions DOC-C512F0F6DDB7 and DOC-97E90CDF5245: it dates the decision only by the decided revisions pinned in the code (DOC-C512F0F6DDB7 revision 5, DOC-97E90CDF5245 revision 1), so later revisions do not move the date and a missing pinned revision stops the step, then designates I-M1 and I-M4 as planned and held and I-M2 and I-M3 as active, and records deferrals for JEM-7 (prior P1), JEM-11 and BULLPEN-271 (prior P2). A done or cancelled ticket's prior priority is recorded as already settled, so it is never restored. It skips any milestone or ticket changed after the latest decision, any closed milestone, and any milestone outside the workspace, in another category or without a free slot, and records each outcome in `one_off_migrations.detail`. INFRA-119 is not touched.

### Work category (BENCH-236)

Every ticket has a work category: `product`, `factory`, `evaluation` or `emergency`. It is separate from `priority` and `work_type`; a P0 ticket is not an emergency unless someone says so. The category comes from the first of these that is set: the ticket's own `work_category` (its intent), the `work_category` of its effective milestone (assigned or inherited from a parent), then the project's `work_category` default. When none is set the ticket counts as `product`. Task detail, full task lists and `ready-queue` (compact too) show `effective_category` `{category, source, source_id, issues}`, where `source` is `ticket`, `milestone`, `project` or `fallback`. `issues` reports `category_missing` (nothing set, fallback used) and `category_ambiguous` (a label names another category but the ticket sets no intent). Agents may set or clear a ticket's `work_category` under the usual claim rules; only Kevin sets a project's or milestone's category. Changes are audited: `updated` and `created` events carry the ticket field, `milestone_updated` carries `work_category` and `work_category_from`, and projects get a `project_category_changed` event. A `dispatch` event with outcome `started` stores the category and its source as they were at the start, so later edits do not rewrite past runs. Existing tickets keep a null intent after the upgrade, and their history is not changed.

Claim-next selects available subtickets before their parents. A parent becomes claimable after all descendants are done/cancelled and its explicit dependencies are done. Parents and milestones close only after their contained work is terminal. Reopen a closed milestone and parent hierarchy before reopening their work. Adding a child to a claimed parent requires that parent's owner and claim token; do not mutate another agent's scope. Moving tickets with conflicting active claims may require releasing those claims first.

## Pick up, renew, and finish

```sh
python3 scripts/wb.py POST /api/claim-next '{"project_id":"map"}'
# Or claim a chosen task:
python3 scripts/wb.py POST /api/tasks/MAP-1/claim '{}'
```

The claim returns the task, its project, a `claim_token`, a `claim_until` timestamp, and the current `version`. Preserve the token privately. List/detail/export responses and the activity feed never include it. No ready work returns HTTP 404. A claim conflict returns HTTP 409.

Use the token with subsequent writes. `wb.py` and the MCP adapter keep it for you in the same per-agent claim-token cache (`~/.config/keg/workbench-claims/<agent>.json`, 0600, locked; `WORKBENCH_CLAIM_CACHE` overrides the path) and send it on `PATCH /api/tasks/{id}`, `submit`, `complete`, `heartbeat`, `release`, `transfer`, `checkpoint`, `delivery`, `POST /api/artifacts` (by `task_id`) and `POST /api/tasks/next` (`complete_current`), across separate processes and after compaction (BENCH-139). `wb.py` prints `claim_token` as `(kept in the claim cache)`; pass `--show-claim-token` only when you must hand it to something else. `WORKBENCH_CLAIM_TOKEN` still overrides the cache; with HTTP use `X-Claim-Token`. Agents may post comments without owning the claim.

```sh
python3 scripts/wb.py POST /api/tasks/MAP-1/heartbeat '{"lease_seconds":1800}'
python3 scripts/wb.py GET /api/tasks/MAP-1
python3 scripts/wb.py POST /api/tasks/MAP-1/comments '{"type":"activity","kind":"progress","text":"Cache implementation is ready; reviewing offline behavior."}'
python3 scripts/wb.py PATCH /api/tasks/MAP-1 '{"version":3,"status":"review","result":"Implemented saved-cafe cache. Evidence: describe checks, files, commit or PR here."}'
```

Use the actual current version rather than the example's `3`. A heartbeat increments version; read it from the response. Read the current task before making an update. A 409 requires rereading and resolving ownership or the edit conflict; do not blindly retry a stale patch.

Claim-next accepts an optional `work_type` filter for agents doing only research or proposal work. Claims and full task reads include document summaries; read those documents for revision feedback before continuing.

Default lease: 30 minutes. Renew at least every 10 minutes during long work. An expired in-progress claim can be picked up by another agent. A worker whose lease expires must stop and reacquire ownership before updating the task; it should inspect any changes made by a replacement worker before continuing. Claims coordinate tickets, not files: agents should still use isolated worktrees and respect repository locks and instructions.

`review`, `blocked`, `done`, `cancelled`, `ready`, and `needs_spec` release the claim. `done` requires a nonempty `result`. A ready ticket with unfinished dependencies remains unclaimable; `GET /api/tasks/ready-queue?claimable=true` (MCP `ready_queue` with `claimable: true`) lists only tickets a claim accepts now, leaving out paused projects and the `dependencies_resolved` blocked tickets. A cancelled dependency counts as finished, except one cancelled as `duplicate` or `superseded` with no successor to re-point to: a `needs_spec`, `ready` or `blocked` dependant keeps it in `blocked_by` until the dependency is removed or replaced. Only `ready` tasks and expired `in_progress` tasks are eligible for pickup.

### Submit and complete: one path (BENCH-195)

Finish a claimed ticket with one of two calls; both send the cached claim token and take the result in the same call:

| Goal | MCP tool | HTTP | Body |
| --- | --- | --- | --- |
| Hand over finished work (auto-done when the server verifies the Proof, otherwise waits for Kevin) | `submit_for_review` | `POST /api/tasks/{id}/submit` | `version`, `result` (required), `review_reason` and `reason` when it needs Kevin |
| Mark done | `complete` | `POST /api/tasks/{id}/complete` | `version`, `result`; `retroactive_reason` instead of a claim for work finished elsewhere |

Both are `update_task` with the status set (`review` or `done`), so every rule below still applies: optimistic version
(without `version` the 409 names `current_version`), claim-token fencing, the Proof gate and review authority. On a task
you submitted that waits in review, call `complete` without `result`: the server verifies the stored result. Agents
never approve; approving, rejecting and requesting changes are Kevin's actions in the web UI.

Every 403 and 409 on these transitions (and on `update_task`, `heartbeat`, `release` and other claim-fenced calls)
carries `next_action`, the call that moves the ticket forward, for example `claim MAP-1, then retry; or complete with
retroactive_reason if the work was finished without a claim`, `heartbeat MAP-1 (or claim it again), then retry`, or
`leave it in review for Kevin`. The `review_reason_required` 400 carries one too.

```sh
python3 scripts/wb.py POST /api/tasks/MAP-1/submit '{"version":4,"result":"Implemented ... ## Proof ..."}'
python3 scripts/wb.py POST /api/tasks/MAP-1/complete '{"version":4,"result":"Shipped ..."}'
```

### The four exits from work (BENCH-145)

Review is only for human decisions. When work stops, it leaves through exactly one of these:

1. **Finished:** `status=done` with a result holding the `## Proof` block (or a submission the server verifies, below).
2. **Merged, not live yet:** stay `in_progress`, or `status=blocked` with a blocker whose `cause` is `release` and resolution `owner` is `agent`.
3. **Needs Kevin:** claim the ticket and call `file_question` (BENCH-309). A second agent confirms Kevin is needed, then he gets one question at a time; the web "Needs you" page shows only that question. A `hands_on` question says in `why` what stops every agent and tool doing it, and asks him to paste a command only for the Jonas, Manta and login exceptions. Agents cannot set resolution `owner` `user` or `shared`: the server answers 403 and names the alternatives. Older user-owned blockers stay readable (`GET /api/your-actions`, MCP `your_actions`), leaving out a ticket with an unfinished prerequisite until it finishes (BENCH-389); a `dependency` or `release` block with a `user_action` is not returned to `ready` when the prerequisite finishes. Kevin, signed in to the web UI, still marks one done from the ticket (`POST /api/tasks/{id}/user-action-done`, optional `note`).
   **Taking a ticket off his list by hand (BENCH-391).** An agent write that removes a ticket waiting on Kevin (blocked with owner `user` or `shared`, his results wait, or a review decision, though leaving review keeps its own rules) should send `off_kevin_list` with exactly one of: `{"answer": {"message_id": "cmsg_...", "words": "<word for word>"}}`; `{"live": {"commit", "live", "review": {"reviewer", "verdict": "pass", "reference", "commit"}}}`, checked like `agent_close`; or `{"withdrawn": "<why nobody needs to answer any more>"}`. This covers `update_task` (status, blocker, owner), `complete`, `submit_for_review` and `claim`. Hiding it counts too: adding an unfinished dependency, or naming a ticket in a paused project as what ends the wait, needs the same field. Submitting a document on a ticket that waits on Kevin leaves the ticket on his list, and revising one while the ticket is in a `decision` review leaves it in review. The reason is kept in a `kevin_wait_lifted` event. `answer.message_id` is a chat `cmsg_...` id or a Telegram message id. For now nothing is refused: a write with no usable reason goes through, and the event is marked `without_reason` (with what was `sent` and why it was `rejected`, if anything was, secrets removed and cut to a fixed length). The refusal is one switch, `REFUSE_WITHOUT_REASON` in `workbench/kevin_list.py`, to be turned on once Bullpen sends Kevin's words.
4. **A human decision:** `status=review` with `review_reason`:
   - `decision`: Kevin must choose. Put the question and the options in `reason`; it is stored as `review_question` and shown in the review queue. A draft that was never submitted, by an agent that never claimed the ticket or moved it to review, is left out of the approval in every review, is listed as another draft, and does not stop the move to review. A document an agent adds or revises after the question was asked does not hold Kevin's approval while it is a draft, and the approval does not cover it (`drafts_not_covered` in the `review_decided` event); a document that was submitted and not yet decided still does. If an agent revises it during the decision review, Kevin's queue keeps showing the submitted revision: his decision is recorded for that revision only, and the newer one stays an unapproved draft (BENCH-391).
   - `security_close`: only for tickets labelled `security`.
   - `proposal_review`: the ticket's document is submitted. A research or proposal ticket, or a planned ticket titled `Investigate:`, completes instead of waiting (recorded as `auto_done` via `proposal_review`) once a linked document is submitted or approved and no proposal/research/decision draft, open subticket, dependency or human-held label (`security`, `human-step`, `decision`, ...) remains. It is judged on the stored task: a request that also changes `title`, `work_type` or `labels` is refused. File follow-up tickets before you submit the document. `submit_document` does this by itself for an agent; an agent revising a submitted document while the ticket waits in this review leaves it in review with the submitted revision still decidable and the newer one an unapproved draft (so does a published document revised during the review; only a revision begun after the review started is left out of the approval), the document stays in the review queue, Kevin's decision on it is still taken after the ticket is done, and requesting changes reopens the ticket to `ready`.

A submission to `review` without `review_reason` is accepted only when it auto-completes (below); otherwise it is refused with 400 `review_reason_required`, listing the problems and these exits. A human's own submission from the web UI needs no reason. The review queue (`GET /api/reviews`) lists items oldest first; `review_load` counts tasks in review across all projects and carries a `warning` once there are more than 5.

### Verified work skips human review (BENCH-115)

Submitting a `planned` or `experimental` task to `review` (or an agent moving it from `review` to `done`) lands it in `done` when the server verifies all of this itself; the done is recorded as an `auto_done` event ("auto-done: verified") and listed under `recently_auto_done` in `GET /api/reviews`, where a human can reopen it:

- the result has a `## Proof` block in the `slop.py proof` format (kegclaude `slopkit/`): lines `change:`, `slop:`, `tests:`, `red/green:`, `ui:`, `live:`, `not verified:`, each filled in or `n/a: <reason>` (an empty `n/a:` is refused). A deploy-only or ops close writes `n/a: <reason>` for `slop:`, `red/green:` and `ui:`, naming the merged PR that carried its own proof (BENCH-132). `live:` may never be `n/a` once a delivery is recorded. A submission that stays in review returns `auto_done: false` and `auto_done_problems`; `validate_proof` dry-runs a result first;
- `tests:` names each command in backticks with `exit 0`; `slop:` (unless n/a) says `check PASS`. A repo without the slop kit writes `slop: n/a: no slopkit in this repo; \`<lint command>\` exit 0`; once an n/a slop line names a command it must be in backticks with every exit code 0 (BENCH-145); `red/green:` is not `NOT PROVEN` and is required for tickets labelled `bug` or `fix`;
- `change:` reads `<sha> on <branch>, pushed to <remote>/<branch>` on `main`/`master` (or the newest delivery recorded for that commit is healthy and from the default branch);
- a runtime change (a real `live:` line or any delivery record) has a `record_delivery` receipt for the commit on the `change:` line, and the newest such receipt has `health_status` healthy from the default branch (BENCH-410); a healthy receipt for another commit, or an older healthy one followed by an unhealthy one, does not count;
- no document is still in draft, in review or awaiting changes, no open subtickets or dependencies;
- the ticket is not `proposal` or `research` and carries none of the labels `human-step`, `human-only`, `human`, `security`, `security-core`, `design-choice`, `decision`, `hold` or any label starting with `needs-kevin`.

Anything else still goes to review (submit) or is refused with 403 listing the problems (review to done). In-progress to done with your claim needs no review, except that a `security` or `security-core` ticket is completed or cancelled only by a human (or cancelled as your own duplicate, see "Your own duplicate security ticket" in `docs/agent-loop.md`), and a ticket carrying another of those labels is completed by an agent (complete, `retroactive_reason`, `next_task` with `complete_current`) only when the latest decision of Kevin's recorded on it says to close it (`closes: true`), and that answer is used once: after the ticket has been completed, cancelled or decided in review, it takes a new one (BENCH-338). Submitting it, or a submitted research document, still never closes it by itself (BENCH-320).

To see how often finished tickets skip Proof lines, `python3 scripts/proof_report.py --days 30` reads done tickets over the API (read-only; `--export FILE` takes a saved `/api/export` instead) and prints, per line, real evidence against `n/a` by project and finisher, the five most common reasons with ticket ids, and a leave / reword / reject recommendation per line (BENCH-163).

Auto-done is judged on the stored task: a request that also changes `work_type`, `labels` or `result` is refused, only a human removes one of those labels (in any status) or retypes a task in review, and only the agent that submitted the task (or a human) may complete or withdraw it. BENCH-145: any authenticated agent (a bearer token, not a bare `X-Agent` header) may also do so once the submitter is unknown or has had no Workbench activity for 24 hours; a `security_close` ticket stays with the human.

Withdrawing from review: the submitting agent (or a human, or any authenticated agent when the submitter is stale) may `PATCH` a task in `review` to `ready` or `blocked` with a required `reason` (blocked also needs its `blocker`). It records a `review_withdrawn` event with who and why. Withdrawing a `decision` review does not answer it: whatever status the ticket passes through next, no agent and no re-evaluation finishes or cancels it until Kevin's answer to that decision is recorded (BENCH-430, BENCH-431). Superseded work: an agent may cancel a ticket with `cancellation` `{"resolution":"superseded","reason":"Replaced by APP-12"}`; the reason must name an existing, non-cancelled ticket in the same project, other than itself. From review this also needs an authenticated agent with the review-exit authority above (the submitter, or any authenticated agent once the submitter is stale), and never applies to `security_close`. Approving, rejecting and requesting changes stay human.

Operators: `python3 -m workbench.admin reevaluate-reviews --db PATH [--dry-run]` closes tasks already in review that meet this rule. It also runs once, at the first start of the release that introduced the rule.

For a handoff, post context and then release:

```sh
python3 scripts/wb.py POST /api/tasks/MAP-1/release '{"reason":"Handing off to another agent; see latest comment."}'
```

### Take back a ticket claimed by one of your lanes

A lane is a sub-identity `<agent>-<lane>` (for example `claude-mac-sweep` under `claude-mac`), with its own claim-token
cache file. `transfer_claim` is enough for the parent to recover its work, with no new route: act as the lane with
`--as`, which uses the lane's cache and your own agent token (a prefix-scoped token admits the lane name; the server
still checks it), and transfer the claim to yourself. The new token lands in your own cache, so you can then
heartbeat, release or finish the ticket as yourself:

```sh
python3 scripts/wb.py --as claude-mac-sweep POST /api/tasks/MAP-1/transfer '{"to_owner":"claude-mac","reason":"lane ended"}'
python3 scripts/wb.py PATCH /api/tasks/MAP-1 '{"version":5,"status":"done","result":"..."}'
```

The MCP adapter's `transfer_claim` also files the recipient's token in the recipient's cache. If the lane's cache has
no token (the lane claimed before BENCH-139 or used another machine), wait for the lease to lapse and `claim` the
ticket with a `reason`; that is recorded as a recovery.

## Coordinate and request infrastructure

```sh
python3 scripts/wb.py POST /api/tasks/MAP-1/comments '{"type":"note","to":"any agent","do":"Check the cache schema."}'
python3 scripts/wb.py POST /api/tasks/MAP-1/comments '{"type":"note","to":"codex","do":"Bump the schema version.","reply_to":12}'
python3 scripts/wb.py GET '/api/events?after=0&project_id=map'
```

`reply_to` is the comment event ID, not a task number. Poll `/api/events` with the returned `next_cursor` at work checkpoints. It returns events in ascending order, 100 per page by default (`limit`, maximum 500); `more: true` means another page is waiting. An empty page preserves the cursor.

Short reads by default (BENCH-192): every MCP list tool (`tasks`, `ready_queue`, `your_actions`, `interrupted_tasks`, `milestones`, `documents`, `artifacts`, `schedules`, `audit`, `search_content`, `events`) sends `limit=10` and `compact=true` unless you pass them, so a default answer stays under about 10k characters. Pass `compact=false` for full rows and `offset` (`after` for events, `before` for audit) for the next page. Over HTTP, `compact=true` on these routes returns short rows: compact events carry `fields` (changed field names) or, for comments, the first 200 characters as `summary`; `ready_queue` also caps `dependencies_resolved` at `limit` and reports `dependencies_resolved_total`; `/api/search` reports `next_offset`. Task lists accept `project_id`, `status`, `q`, `label`, `claim_owner`, `work_type`, `limit` (maximum 500), and `offset`. On every list route a `limit` above the maximum is capped, while a `limit` below 1 or a negative `offset` is refused with 400 (BENCH-281).

For an infrastructure request, create a ticket under `infra` with a clear requested outcome, the app's requirements, acceptance criteria, and label `infrastructure`. Add its task ID to an application ticket's `depends_on` only when implementation truly needs to wait. Keep conversation and handoff evidence on those tickets. Workbench does not query or mirror deployment state from Keg in this version.

For document creation, revisions, and submitting work for human review, see [document workflow](documents.md). A submission can attach a `decision` with chosen buttons and single-choice or multi-select questions; read the human answers from the `document` tool.

## HTTP reference

API clients send `Authorization: Bearer <agent token>` and `X-Agent: <actor>` (see [Authentication](#authentication-bench-85)). The name `human` (any case) is reserved for the web UI and is rejected as an `X-Agent` value. Requests without `X-Agent` or a token are browser requests: `human` with the signed-in session, otherwise `signed-out`, in every rollout mode (BENCH-277). Browser writes require `X-Workbench-Request: 1` and the browser-set `Sec-Fetch-Site: same-origin` header; those headers alone never count as Kevin.

| Method | Path | Purpose |
| --- | --- | --- |
| GET, POST | `/api/heartbeats` | Schedule-run and job heartbeats; `late` lists runs overdue by more than `grace_seconds`. Jobs outside Workbench POST `{name, next_due_at or every_seconds, detail?}` after each run. Schedule recurrences take an IANA `timezone`. See [heartbeats.md](heartbeats.md) (BENCH-172) |
| GET, POST | `/api/okr/restarts` | Time to recover after a restart (BENCH-213). `GET ?days=30` (1-366) lists each restart newest first with `started_at`, `start_event`, `ready_at`, `end_event` and `recovery_seconds`, plus `mean_recovery_seconds` over the recovered ones, `not_recovered` and `by_service`. Workbench records its own: start is the process start, or the host boot when the host rebooted since its previous start; end is its first `/readyz` or `/healthz` 200. Other services (runner, controller) POST `{service, started_at, start_event}` when they start and the same `service`/`started_at` with `ready_at` and `end_event` (first job started) when they recover; timestamps are Unix seconds and the first recorded end is kept |
| GET, POST | `/api/projects` | List or create project context; `GET ?compact=true` returns only `id`, `name`, `active_tasks` and `status` (the MCP `projects` tool defaults to compact; pass `detail=true` for everything) |
| PATCH | `/api/projects/{id}` | Edit project context. `page_id` names the document shown as the project page (empty clears it). `require_proof` (true or false) makes `planned` and `experimental` tickets need a complete `## Proof` block before they move to review or done (research and proposal tickets are exempt; the error lists each missing line and says to run `slop.py proof`). `status` (`active`, `paused`, `archived`) with `status_reason` and `resume_on` (YYYY-MM-DD) puts a project on hold: its tickets leave `ready-queue`, `claim-next` and `next_task`, and claiming one returns 409 `project_paused` (heartbeat, release and transfer still work). Its tickets also leave `your-actions`, `GET /api/tasks?status=blocked` or `status=review`, the Blocked and Review tab counts and the review queue (BENCH-185), as do blocked tickets elsewhere that wait on one of its tickets (blocker `resolution.task_id` or an unfinished dependency), without changing status; `include_paused=true` or a `project_id` naming the project shows them, a direct id read always works, and they return when the project is active again. Pausing also parks the project's `ready` and `blocked` tickets as `needs_spec` with label `paused-project` (the status and blocker it had stay in the audit event), a ready or blocked ticket filed into a paused project is parked on creation, a ticket blocked on Kevin (owner `user` or `shared`) is never parked and keeps its blocker (BENCH-391), and resuming returns labelled `needs_spec` tickets to the status and blocker they had when parked, or to `ready` when none was recorded or the wait ended during the pause, except those with `source.external`, which stay in triage (BENCH-186, BENCH-401). Schedules of a paused or archived project file nothing: each due run is skipped and a manual run returns 409 `project_paused`. |
| GET, POST | `/api/milestones` | List/filter (`project_id`, `scope`, `status`, `q`) or create project milestones and workspace initiatives. Lifting a dispatch hold, major initiatives and `work_category` need the signed-in session, here and on `PATCH` |
| GET, PATCH | `/api/milestones/{id}` | Read contained work or edit with `version` |
| GET, POST | `/api/tasks` | Search/list or file tickets; `GET ?compact=true` returns summary fields, `GET ?view=list` the short row fields the web task list shows (no description, acceptance, result or checkpoint; trimmed blocker, receipt and subtask progress). `/api/tasks/{id}` and the list without these options return every field |
| GET, PATCH | `/api/tasks/{id}` | Read full context or edit with `version`. Comments come in full; every other event is a short line (`id`, `kind`, `actor`, `created_at`, changed `fields`). `?events=full` returns every event with its body, including old and new text of edits (BENCH-154). `?view=brief` is what MCP `task`, `claim` and `next_task` return: the short typed read, with `omitted` naming the argument (`full`, `comments=all`, `events=full`) that returns each part (BENCH-344) |
| POST | `/api/tasks/{id}/comments` | `{type, <type fields>, links?, next?, waiting_for?, reply_to?}`; `body` is the untyped form. Fields are listed in [the loop](agent-loop.md#ticket-format-bench-344) and defined in `workbench/ticket_schema.py` |
| PATCH | `/api/tasks/{id}` (`inferred_dependencies`) | `[{id, reason}]` labels dependencies this request adds as inferred ordering; send them in `depends_on` too |
| GET | `/api/documents/{id}?revisions=summary` | Current content plus revision numbers (MCP `document` default); `revisions=all` adds every revision's text |
| POST | `/api/claim-next` | Claim next eligible ticket in `project_id` |
| POST | `/api/tasks/{id}/claim` | Claim a chosen ticket. A ticket waiting on unfinished dependencies returns 409 `unfinished_dependencies` with `task_status` and `blocking` (`[{id, status}]`); any other non-ready ticket returns 409 `task_not_ready` (BENCH-190) |
| POST | `/api/tasks/{id}/heartbeat` | Renew ownership |
| POST | `/api/tasks/{id}/submit` | Move claimed work to review with `result` (auto-done when verified); see BENCH-195 above |
| POST | `/api/tasks/{id}/complete` | Mark done with your claim and `result`, or `retroactive_reason` |
| POST | `/api/tasks/{id}/checkpoint` | Save a fenced recovery checkpoint without renewing the lease |
| POST | `/api/tasks/{id}/release` | Return work to ready |
| GET | `/api/tasks/interrupted` | Find expired or stalled in-progress claims |
| GET | `/api/tasks/probably-finished` | Open, unclaimed tickets (not `in_progress`) whose work looks finished: newest delivery receipt `healthy`, an approved linked document, or every subtask done or cancelled with at least one done. Each item lists `rules` and `evidence`; read-only, never closes a ticket (BENCH-159). Shown on the Blocked tab as "Probably finished" |
| GET | `/api/tasks/stuck-chains` | Blocked tickets whose wait chain can never reach done: `reason` `circular` (the chain of `depends_on`, `blocked_by` and `blocker.resolution.task_id` links loops; `cycle` lists it) or `cancelled_resolution` (the chain reaches a block whose resolution names a cancelled ticket). Each item has `chain` from the ticket to the problem. Optional `project_id`; read-only (BENCH-174) |
| GET | `/api/upcoming` | Dates coming up in active projects (BENCH-346, MCP `upcoming`): overdue first, then earliest. `kind` is `milestone` (planned or active, by target date), `check_back` (blocked and waiting tickets, with `status`), `project_resume` (paused projects with a resume date; nothing else from a paused or archived project is listed), `schedule` (next run) or `follow_up` (open follow-ups, with `source`; `id` is its key). Each row has `kind`, `id`, `project_id`, `title`, `overdue` and `due`: a Toronto day, or a Toronto time when one is stored. `from` and `to` are inclusive Toronto days (`from` also drops older overdue rows). `counts` covers every page. Agent check-backs set by a rule (the 24-hour default, `Leon reviews`, a wait with a `condition`, or one that keeps coming back) are only counted in `routine_check_backs_hidden`; `include_routine=true` lists them. `limit` defaults to 50, maximum 200 |
| POST | `/api/follow-ups` | Add, change or complete a dated follow-up (BENCH-347, MCP `save_follow_up`). `key` is stable: repeating it updates the same row. A new one needs `project_id`, `title`, `due` (YYYY-MM-DD) and `source`; `done: true` completes it, `done: false` reopens it. Nothing is deleted |
| POST | `/api/incidents` | File an incident, or update one with `id` and `version` (BENCH-350, MCP `save_incident`): `project_id`, `happened_at`, `broke`, `cause`, `prevention` (ticket ids). It is stored as a document of kind `incident`: list with `/api/documents?kind=incident`, search with `/api/search` |
| GET | `/api/your-actions` | Blocked tickets waiting on the user (owner `user` or `shared`), oldest first, with `user_action` and `count` |
| POST | `/api/tasks/{id}/user-action-done` | Signed-in session only: the manual step is done; the ticket returns to `ready` |
| GET | `/api/events?after={id}` | Consume activity by cursor; `limit` (default 100) and `compact=true` |
| GET, POST | `/api/documents` | List/filter documents or create a task document |
| GET, PATCH | `/api/documents/{id}` | Read revisions/reviews or save a new revision |
| POST | `/api/documents/{id}/reviews` | Submit for review; human decisions require the signed-in session |
| GET | `/api/export` | Consistent JSON snapshot without credentials |

All timestamps are Unix seconds in UTC. IDs, versions, dependency IDs, structured event metadata, and claim ownership are explicit JSON fields. A successful idempotent create returns the existing ticket with the same creation response status. API errors return `{"error":"message"}` with an appropriate HTTP status.

### Recover interrupted work

`GET /api/tasks/interrupted` lists in-progress tasks with expired leases, plus P0/P1 tasks with no recorded activity for more than five minutes. Results sort by priority and last activity and include the last checkpoint. For an expired claim, or a stalled P0/P1 claim, `POST /api/tasks/{id}/claim` can take ownership with a required `reason`; the new claim rotates the token and task version and records `claim_recovered` with both owners and the rationale. Normal claim fencing rejects updates from the previous token. P2/P3 claims cannot be preempted while their lease remains active.

An active worker can post a checkpoint using its claim token:

```json
{"worktree_path":"/path/to/worktree","git_branch":"task/feature","last_commit_sha":"abc123","progress_summary":"Store logic is complete","step":"Wire HTTP and MCP routes"}
```

The web UI flags these tickets with an amber "Agent stalled / lease expired" badge in lists and in the task dialog, shows the checkpoint as a Recovery checkpoint panel, and offers a "Resume / Re-queue task" button that returns the task to `ready` (keeping the checkpoint) for the next agent. When Kevin edits such a ticket without choosing a new status, it stays `in_progress` with its owner (BENCH-405); every other actor still needs the claim token. See the interrupted-agent sweep in `docs/agent-loop.md`.

The server also sweeps orphaned claims on its own (BENCH-148). Every `LEASE_SWEEP_SECONDS` (default 900), any `in_progress` task whose lease ended more than `LEASE_REQUEUE_GRACE_SECONDS` ago (default 7200) with no event or edit since is moved back to `ready`: the claim is cleared, the checkpoint is kept for the next claimer, and a `claim_expired_requeued` event (actor `lease-sweep`) records the old owner, lease end and last activity. Review and done tasks, active leases and tasks touched after expiry are left alone; blocked tasks follow the check-again rules under "Structured blockers". `GET /api/your-actions` reports how many were requeued in the last 24 hours as `requeued_last_day`.

Checkpoint writes increment the task version and count as activity, but do not extend `claim_until`; continue using heartbeat for lease renewal. The returned task and a successor's claim response include the checkpoint.

Boardroom pulls changes from Workbench on its own schedule; Workbench never writes into Boardroom (BENCH-222). `GET /api/boardroom/sync?cursor=<cursor>&limit=<1-1000>` returns `tasks` changed after the cursor (by `updated_at`, then id), new task `events` (by id; `dispatch` events are the usage record) and new agent `runs` (run metrics, by `recorded_at`), plus the next `cursor` and `more` when any stream had rows left over. Omit `cursor` for the first pull, store the returned one and send it back next time; an idle pull returns the same cursor. Only a signed-in session or a token minted with the `boardroom_sync` capability can read it, since it carries run metrics. Claim tokens are never included. Workbench keeps no raw MCP call log (the MCP adapter runs on the agent's machine), so the feed has none. Asks resolved in Boardroom come back through `POST /api/boardroom/asks/{id}/resolve`.

Boardroom threads (BENCH-179) are conversations in the Boardroom topic where Leon and the Chief of Staff post. A `boardroom_write` token opens one with `POST /api/boardroom/threads {"thread":"pricing-review","title":"Pricing"}`, posts with `POST /api/boardroom/threads/{thread}/posts {"author":"leon"|"chief-of-staff","text":"...","records":["BR-..."]}` (`records` names decisions already written through `POST /api/boardroom/records`), and closes with `POST /api/boardroom/threads/{thread}/close {"memory_diff":["BR-..."],"no_changes":false}`. Posting or closing an unopened thread is a 404; posting to or closing a closed thread is a 409. A close with an empty `memory_diff` and no `no_changes: true` is flagged (BENCH-173). Each step writes a `thread_opened`, `thread_posted` or `thread_closed` event, so Boardroom sees new posts in its sync pull. `GET /api/boardroom/threads/{thread}` (signed-in session or `boardroom_sync` token) returns the posts, the close and `telegram`: the thread as plain-text messages of at most 4096 characters each, ready for Boardroom to send to Kevin's Telegram topic. Workbench itself never sends them.

MCP implementation references: [stdio transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports), [lifecycle](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle), and [tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools).


## Deployment hand-off

Deployment is owned by an external system, not by Workbench. Workbench does not call it automatically, start deployments, or store deployment credentials. Before preparing a release, confirm the build context contains only the ticket's completed changes; if unrelated dirty edits cannot be excluded without modifying user work, stop and report the blocker.

When a deployment tool is used, set `WORKBENCH_TASK_ID` to the claimed task and `KEG_AGENT` to a unique worker label. Workbench claim tokens stay private to Workbench and are never sent to the deployment tool. Renew the claim independently while polling jobs. Record job and release IDs, the immutable image, the URL, and health evidence in the task result. Accepted jobs may outlive a claim; after ownership loss stop initiating work and reconcile existing job IDs before retrying.

If the deployment tool reports a requirements mismatch, link the infrastructure ticket it returns in `depends_on`, record the request ID and handoff, and mark the originating task blocked. After the dependency is completed, re-claim and re-plan. Delivery of a request is not approval, and ticket completion is not a substitute for fresh configuration.

## UI evidence (BENCH-108)

A ticket that changes the web UI attaches a browser run as release evidence. `node scripts/ui_smoke.mjs --local` starts a seeded temp server, drives headless Chrome through the dashboard, a project (both filter menus opened and checked to stay inside the page width), the review queue (every entry opened, and an expanded document checked across a refresh period), the task modal, audit and stats, and writes one PNG per view plus `report.json`. Pass a URL instead of `--local` to check a live server read-only. Add `--only <pattern>` to run just the views whose name matches. It exits 1 and names the failing views on any console error, uncaught exception or empty render. It needs Chrome and is not part of `npm test`. Attach `report.json` and the screenshots with `save_artifact`, and cite the artifact in the `ui:` line of the Proof block. Views and routes: `docs/feature-map.md`.

## Dispatch audit log

Open `/?view=audit` for the workspace audit log, or select **Audit log** in the
workspace navigation. Project selection filters the log. Entries are newest
first by event ID; **Load older entries** uses a stable `before` cursor and
**Refresh log** starts a fresh page. Task and result links open task details.
The result section renders Markdown links with the existing safe link rules.

The external coordinator records each actual dispatch once with MCP
`record_dispatch` or `POST /api/tasks/{id}/dispatches`:

```json
{"machine":"MBP","coordinator":"code-coordinator","model":"gpt-6.1-sol","phase":"implementation","effort":"medium"}
```

Use public display labels only. Never send claim tokens, credentials, raw host
configuration or private prompt content in dispatch metadata. `X-Agent` records
who reported the event; `machine` and `coordinator` explicitly describe the
origin. Recording a dispatch does not claim a ticket or launch an agent. The
worker must still claim it before coding. Supported dispatch reasoning effort
is `medium`.

### When the server is newer than the MCP adapter

A running MCP adapter keeps pace with server releases without a session restart (BENCH-138). Each tool call checks the
server's `mcp_schema_version` (`GET /api/meta`, cached for a minute); when the server is newer, the adapter fetches
`GET /api/mcp/tools`, adopts the server's tool definitions, argument schemas and REST routes, and sends
`notifications/tools/list_changed` so the client lists tools again. Calls still go through the ordinary REST API with
the agent's own credentials, and the claim-token cache keeps filling `claim_token` for routed tools (`update_task`, `submit_for_review`, `complete`,
`heartbeat`, `release`, `checkpoint`, `record_delivery`, `transfer_claim`, and `save_artifact` by `task_id`).

The adapter fetches the catalog rather than passing unknown tools and arguments through because the server owns the
tool surface: new tools need the adapter to know their route and schema, and validated schemas keep the field-named
argument errors. Arguments it still does not know are forwarded with a note only when the catalog could not be fetched.

If a response carries the `adapter_outdated` warning (BENCH-133: adapter and server versions and a reload step), the
adapter could not adopt the server's catalog: it predates BENCH-138, the catalog request failed, or a new tool needs
adapter code. Then:

1. Call `tools/list` again (or the client's tool refresh) once; if the warning stops, carry on.
2. Otherwise stop and ask the user to reload the Workbench MCP server (restart the client or reconnect the MCP). Do not
   route around it with curl, `wb.py` or the web UI: `wb.py` shares the claim-token cache but not the tool contracts, and a missing tool such as
   `validate_proof` or `save_artifact` is worth the reload. Keep the claim; the token survives the reload in the
   claim-token cache.
`phase` may be `planning` or `implementation`; older dispatch callers may omit it, and historical events then show an unknown phase.

`GET /api/audit?limit=50&before={event_id}&project_id={project_key}&event_type={type}` returns
`items` and `next_before` (null on the last page). Dispatches, claims, releases,
creations and status transitions appear in the log. Each entry has task/title,
project, actor, timestamp and explicit metadata. Completion durations use the
latest recorded claim before that completion, within its completion cycle;
they are elapsed wall time rather than accumulated execution time. Missing
historical starts produce an unavailable duration. Historical model/machine
information is never inferred from agent names. The existing ascending
`/api/events` stream and its `after` cursor are unchanged.

Omit `event_type` for all lifecycle activity. Supported values are `dispatch`,
`claim`, `release`, `created`, `status` (all task status/cancellation transitions),
`completed` (transitions to done, including task approvals), and `review` (task and document decisions).
Unknown values return 400. The MCP `audit` tool accepts the same optional field.
Filtering and project scope apply before cursor pagination; continue with the same
filters and `next_before` to avoid mixing result sets. The web selector resets
pagination and persists its selection in the `audit_type` URL parameter, including
refresh and browser history. Reload the MCP adapter after deployment to expose its
new schema in existing agent sessions.


## Structured blockers

When setting a task to `blocked`, send `blocker` through create/update HTTP or MCP:

```json
{"blocker":{"cause":"access_environment","reason":"The preview cannot reach the service.","resolution":{"owner":"external_party","action":"Grant the preview agent access to the service.","url":"https://example.com/access"}}}
```

Causes: `dependency`, `external_system`, `access_environment`, `user_input`,
`verification`, `missing_information`, `resource`, `release`, or `custom`. The custom reason
is free text and can describe any blocker. Prefer a structured cause when it fits.
Use `release` for work that is merged and only waits to go live (BENCH-441). It
follows every rule below for `dependency` and loosens no approval rule: with
owner `user` or `shared` the ticket still waits on Kevin. Lists and detail carry
a read-only `waits_for_release`. It is true for a blocked ticket whose cause is
`release`, or whose condition is `finished_live` (any cause) or `commit_live`
(cause `dependency`), so older `dependency` waits with such a condition count
too. The action text `ships with next self-deploy` alone does not count: it can
be an unverified claim that the work is merged. It is false when the owner is
`user` or `shared`,
the cause is `user_input`, Kevin holds the ticket, a security, hold or human
label is on it, it `keeps_coming_back`, or a prerequisite or the ticket named in
`resolution.task_id` is unfinished. The Blocked page lists these under "Waiting for a release" with no stale
flag, and the milestone summary, dashboard, forecast, repeat-block and rework
numbers do not count them as stuck or failed.
Resolution owners: `agent`, `user`, `dependency_owner`, `external_party`, `shared`.
Agents cannot set `user` or `shared`; they ask Kevin with `file_question`.
Always give a specific `action`; for `shared`, also give a separate `user_action`
so the human knows their part. For `user`, `user_action` may refine the overall
action. `user_action` holds the exact commands and click paths as numbered steps,
not a summary. Optional `task_id` links an existing ticket; optional `url` must be HTTP(S)
without embedded credentials. Existing `depends_on`/`blocked_by` links remain the
source of truth for task prerequisites. Blocking (update or release to `blocked`)
with cause `dependency` and a `task_id` also adds that ticket to `depends_on`
once, with a `dependency_added` event, so the ticket is not offered again before
it finishes; a cycle or parent/subticket order conflict is refused (409) and
nothing is saved. Newly naming a ticket
that is already `done` (or `cancelled`, when the cause is `dependency` or `release`) is
refused (409) in a `dependency_owner` wait, whatever its `check_after`, and in an
`agent` wait that has none; `user`, `shared` and `external_party` waits are not
checked. When the last dependency finishes, a ticket blocked with cause
`dependency` or `release` returns to `ready` with a `dependencies_released` event, unless its
resolution `owner` is `user` or `shared`: that wait stays on Kevin's list until it
is done. Blocks with any other cause never add an edge and stay blocked.

Check-again dates (BENCH-157): a blocker may carry `check_after`, epoch seconds or
an ISO 8601 time (UTC without an offset); it is stored as epoch seconds. A block
whose resolution `owner` is `agent` needs `check_after` or a `task_id`. When it has
neither, the server sets `check_after` to 24 hours later and the create, update or
release response carries a `warnings` entry saying so (older clients keep working).
With `WORKBENCH_STRICT_SCHEMA=1`, the value in the Dockerfile, an agent's block with no clearing condition is refused instead.
The lease sweep (every `LEASE_SWEEP_SECONDS`) returns an agent-owned blocked ticket
whose `check_after` has passed to `ready`, clears its blocker and records a
`block_expired` event (actor `lease-sweep`) with the reason, date and expiry count.
Tickets still waiting on an unfinished dependency are left alone, and blocks owned
by anyone other than `agent` (including `user` and `shared`) are never reopened.
A block that only time would retry (its action is `Leon reviews`, or its cause is
`dependency` or `release` and the server chose the date, stored as `check_after_default`, with no
`task_id`, linked ticket or condition) stays blocked for a week (BENCH-328, BENCH-333),
is retried once, and goes stale if it blocks the same way again. For any block, the
third unchanged expiry leaves the ticket blocked, sets a weekly `check_after` and sets
`keeps_coming_back: true` on the blocker; the Blocked page lists it under "Keeps
coming back". A wait may name `resolution.condition`, agent-owned only: `{"kind": "commit_live", "project",
"commit"}` returns it to Ready once a live release record covers the commit (POST /api/live-releases, human sessions and authenticated listed writers only), and `{"kind": "hold_cleared", "label"}` returns it once the ticket no longer carries that label in any spelling (case, spaces, `_` and `-` are not told apart). `{"kind": "finished_live", "project", "commit", "proof", "open_check"}` closes the ticket as done once the commit is live, but only when a human or the agent holding the claim set the wait (Workbench records `set_by` and `set_with_authority`; values sent for them are ignored), no check is open, the proof names the commit, the ticket is not in the `bullpen` project (whoever set the wait), Kevin has neither spoken on the ticket nor been asked about it, no needs-kevin*, hold or human-only label is on it and its prerequisites are done. The close records an `auto_done` event with `via: release` under that agent; otherwise the ticket moves to review attributed to that agent, except a `release-finding` ticket filed by `bullpen-release`, with no security, hold or human label and nothing said or asked of Kevin on it, which returns to Ready for an agent. The release job (`bullpen-release` only) may add `confirmed: {"<ticket>": {"commits": [...], "asked": {title, description, acceptance, work_type, labels}}}` to the live release record: a second agent judged that the shipped commits do what that text asks. Such a ticket closes before waits are reassessed, unless its text changed, someone other than the authenticated creator edited its text or labels last, an agent changed its work_type, it carries a security, hold or human label, Kevin has spoken on it or been asked about it, or its wait has any other open check than the release itself. The response lists what closed in `closed`. The same record may carry `removed: ["<sha>", ...]`: commits this release reverted or took out. They stop counting as live on the ticket read (see "Progress stage") until a later release covers them again; waits do not read it. The release job alone may also send `landed: {"<ticket>": {"state": "in_effect"|"partly_removed"|"removed"|"unknown", "commits": ["<sha>", ...]}}`: for each unfinished ticket, the commits on main that name it and whether their work is still in the running code. It sets the ticket's progress stage only; it closes nothing and meets no wait. On upgrade, blocked agent-owned tickets with neither a date nor a
`task_id` get a `check_after` spread evenly over the next 48 hours.

Set `blocker` to null to clear the recorded details. Moving a ticket out of
`blocked`, by any path, clears the stored blocker (BENCH-377); an update or a
document submission or review that does so records `blocker: null` in its
`updated` event. Blocking the ticket again needs a new `blocker`.
Legacy callers may omit the object; those tickets show “Block reason not recorded”
instead of guessing a reason or claiming the user has no action. New browser
forms guide authors to enter cause, resolution owner and action before saving a
blocked ticket. This additive schema upgrade preserves existing rows and exports.

### Progress stage (BENCH-354)

`now.stage` on every task read (`?view=brief`, MCP `task` and `claim`, and full detail) says how far the work got. Workbench derives it on each read from existing records, for old tickets too; no caller can set it and it is not a status. `now.stage_from` lists the facts behind it: `fact`, `by` (who recorded it), `at`, `source`, `commit` and `trust`.

| Stage | Record behind it |
| --- | --- |
| `not recorded` | No delivery receipt, `finished_live` wait or confirmed close |
| `built` | The newest record is a delivery receipt from a branch other than the default |
| `merged` | The newest record is a default-branch delivery receipt or a `finished_live` wait |
| `live, not confirmed` | A live release record covers that commit and it is still in effect |
| `merged, no longer live` | A release covered the commit, but a later one lists it in `removed` or rolled back to before it (`built, no longer live` for a branch receipt) |
| `partly live` | The release job found that only part of the work named for the ticket is still in the running code |
| `merged, live state unknown` | The release job could not tell whether the commits naming the ticket are still in the running code |
| `confirmed` | The release job closed the ticket on a second agent's check, nothing newer was recorded, and the commit is still live |

- `built` and `merged` end in `, reported` when an agent wrote the record: that is its own word, not proof. A healthy receipt with a live URL is still only `merged, reported`. `trust` is `recorded` for a human's record, and for a release record written by someone who never held a claim on the ticket.
- Commits made outside a run count through the running release's `landed` map, on unfinished tickets only. It can fill `not recorded` and can lower or confirm a ticket's own delivery; it does not make undelivered rework read as live. A later release record without the map drops it.
- Only `confirmed` means finished. A ticket can be `done` and still read `live, not confirmed`.
- Only the newest named commit counts, so rework in progress does not read as live because an older commit is.
- Release records list what each release added, so they are read in order. A new record whose `commit_sha` is the head of an earlier release is a rollback to it: everything released in between stops counting. Voided records are ignored.
- A `commit_live` wait may name another ticket's commit, so it is not used.

### Waiting for results (BENCH-198)

An experiment or long-running measurement is not blocked: it is waiting for results.
Only a claimed ticket can wait: `claim` it first (move a `blocked` ticket to `ready`, then claim).
Move it with `update_task` to `status: "waiting_for_results"` and a `waiting` object:
`check_after` (epoch seconds or ISO 8601, in the future), `reason` (what is running),
`metric` (the metric or condition to read) and optional `closes_when` (the result that
closes it). The server records `waiting.owner` as the caller, releases the claim and
clears any blocker. Create and batch create refuse this status.

The ticket counts as active work (dashboard work in progress, forecasts) and stays
out of the blocked list, the ready queue and `your_actions`. Editing it while it waits
keeps the stored `waiting`. When `check_after` passes, the lease sweep records a
`results_due` event and returns it to its owner: to `ready` for an agent owner (the
coordinator claims it and reads `waiting.metric`), or to `blocked` with a user-owned
`verification` blocker, so it lands in `your_actions`, when a human set it. The
`waiting` record stays on the ticket for context and is cleared when it reaches
`done` or `cancelled`; close it with a `result` that states the reading.

### Task list ordering and completion dates

`GET /api/tasks` accepts `sort_by=task|priority|agent|updated|completed` and `sort_direction=asc|desc`. `priority` (0 to 3) and `label` (any letter case) filter the list. Sorting is applied before `limit`/`offset`, with stable creation-time/ID ties; empty agents sort last. Status `active` excludes done/cancelled, and `all` includes every status. Without an explicit sort, `status=done` orders newest completion first; other lists keep queue order.

`completed_at` is a read-only Unix timestamp recorded when a task enters done (including human approval), retained through later edits, and cleared if reopened. Schema 6 fills legacy dates only from explicit completion audit events. Null means the completion date is unknown; completed ordering then uses `updated_at` as an honest fallback. The Completed table labels those dates unknown and shows the last update separately. Web sorting is preserved in `task_sort`/`task_order` URL parameters and browser history; entering a status tab restores its default order.

### Kevin's hold (BENCH-309)

Every ticket read returns `held_for_human`: the labels, in folded form, that keep the ticket with a human (empty when none). Workbench owns this rule; callers that decide whether a ticket may start read the field instead of matching labels themselves (BENCH-418).

A run Kevin stops, or a start he denies, is a hold on the ticket: it is `blocked`, `kevin_hold` names who recorded it, and no agent write or sweep moves it or rewrites its blocker. Placing or lifting one needs Kevin: his web sign-in, or a `boardroom_approve` token with his Telegram id.

- `POST /api/boardroom/holds` `{task_id, reason, action?, telegram_user_id}`: blocks the ticket, ends any claim, and records the hold. Repeating it changes nothing.
- `POST /api/boardroom/holds/lift` `{task_id, version, telegram_user_id}`: removes the hold and leaves the ticket `blocked`, so the caller then moves it.

Kevin moving the ticket in the web UI, or marking it done there, also lifts the hold.

A filed question never returns its ticket straight to Ready. A question filed before options carried an effect holds only on a label that opens with a refusal. A `proceed` answer whose label opens with a word of refusal still holds. Each option states its `effect`: `proceed` or `refuse` (the default). Every surface shows the effect from that field, ahead of the label. Kevin choosing a `refuse` option puts the ticket on Kevin's hold. A `proceed` answer, a second agent's decline, a withdrawal, an edit of Kevin's that settles it, or expiry sends it to `needs_spec`. A lapsed recommendation counts as that answer, so it holds unless its option says `proceed`.

Once, on the first start with this rule, two kinds of earlier stop or denial (a user-owned blocker with one of the "Move the ticket back to Ready ..." actions) get a hold: a `blocked` ticket whose current blocker is one, unless a later lift stands, and a ticket a project pause parked on one with nothing newer since (no other status or blocker change, claim or release). Tickets restarted since, and tickets with a newer blocker, are left alone. An agent also cannot put a ticket back to `blocked` on a user or shared blocker that is already stored on it.

## Usage rows (BENCH-237)

Bullpen reports one Claude usage row per attempt (session) and ticket, or per SDK turn with no ticket, to
`POST /api/usage-rows`. The sender's outbox and field names are BULLPEN-219's.

- Writes need an agent token (401 without one, 403 for a signed-in person). The row belongs to the token's
  agent; a body `agent` naming anyone else is refused with 403.
- Body: `idempotency_key`, `session_id`, `task_id` (null for unattributed work), `source` (lowercase name such as
  `coordinator` or `leon_chat`), `recorded_at` (ISO time with a zone, never more than 10 minutes ahead; late rows
  are fine), and optional `machine`, `model`, `input_tokens`, `output_tokens`, `cache_read_input_tokens`,
  `cache_creation_input_tokens`, `estimated_cost_usd`, `quality_flags` (list of lowercase names such as
  `partial`), and (BULLPEN-219) `run_id` (text up to 200 characters), `attempt` (whole number), `model_usage`
  (object of up to 20 model names, each with the four `*_tokens` counts, null when unknown) and (BULLPEN-640)
  `chosen_model` (the model the sender started the attempt on, text up to 300 characters). The key must be `session_id:task_id` (`:unattributed` when there is no ticket), optionally followed
  by `:turn`, so a genuine retry (a new session) is a new row. Body limit 16 KB.
- Missing or null counts are stored as unknown, never as zero. Other fields (prompts, credentials) are never stored.
- 201: stored. 409 `usage_row_duplicate`: the key is already held with the same or less detail. 409
  `usage_row_conflict`: the key is held with different known values; the first row is kept. 200 with
  `reconciled`: a later post of the same key filled fields that were unknown; known values never change, except that
  a row flagged `interrupted` is replaced (BENCH-279) by a later post of the same key with a known
  `output_tokens` and no `interrupted` flag: its known values and its `quality_flags` win.
  400: malformed (the sender refuses the row for good).
- `GET /api/usage-rows?days=7&idempotency_key=...` returns `tickets` (per ticket, `unattributed` for no ticket:
  rows, sessions, sums of known values and `<field>_unknown` counts, `flagged_rows`) and the latest 100 `items`.
  Kevin's session sees every reporter; an agent token sees only its own rows; no credential gets 401.

`GET /api/usage-rows/daily?days=7` (BENCH-387) sums the same rows per Toronto day, ticket, reporter and source,
with tokens split by model and cache category, and names what is missing under `coverage` and each item's `gaps`.
The same readers apply: Kevin sees every reporter, an agent token only its own rows.

`scripts/mac_ticket_usage.py` (BENCH-177) is run by the Mac's daily job. It reports closed days of Claude Code
transcripts, one row per ticket and day (so a copied transcript cannot count twice), and files a call under a
ticket only between a successful Workbench claim and its end (or two hours without a Workbench call naming it).
Claims made with `wb.py` in a shell are not read. Everything else is `unattributed`.

Usage caps: `POST /api/usage-caps` with `metric` (`list_price` or `paid`), `period` (`day`, `week`, `month`),
optional `source` (list price only) and `limit_usd` (null removes it). Only Kevin, or `claude-mac` recording
his number, may set one. A passed cap files one Boardroom Ask per cap, period and limit and stops nothing;
changing or removing the cap retires its open Asks.
`GET /api/usage-caps` shows each cap and its current figure, or `not set`.

## Authentication (BENCH-85)

The actor of a request comes from a credential, not from a header.

- **Agents** send `Authorization: Bearer wbt_...`. Each token maps to one agent name (`exact` scope) or to a name and its `<name>-*` children (`prefix` scope). `X-Agent` is then only a label inside that scope: a token sent with an X-Agent outside its scope gets 403 `agent_mismatch`, in every mode.
- **The administrator** signs in to the web UI with a password. The session cookie is HttpOnly and SameSite=Strict; session writes still need the same-origin browser headers. `human` can't be issued a token. With `COOKIE_SECURE=1` the cookie is `__Host-wb_session`.
- **Other origins are refused** (BENCH-96): a write or WebSocket upgrade whose `Origin` does not match the request's `Host` (host and port) gets 403 `cross_origin`, whatever credential it carries. Agents and the CLI send no `Origin`. A reverse proxy in front of Workbench must pass `Host` through unchanged. Workbench sends no CORS headers.
- Every task carries `created_by_authenticated`, true only when the creator held a valid token or the signed-in session. `GET /api/tasks/<id>` returns it, and `GET /api/auth/info` (no credential needed) returns `{mode, login_configured, authenticated_since, address_seen}` (`address_seen` is the caller's own address as sign-in throttling counts it). Task list summaries carry `created_by`, `created_at` and `created_by_authenticated`. `authenticated_since` is recorded once, the first time the server starts in `enforce`, and never changes.
- Every task also carries `claim_owner_authenticated` (BENCH-335), true only when the current `claim_owner` claimed with a valid token or the signed-in session. It is false for an unauthenticated claim, a transferred claim and a ticket with no claim owner; a signed-in heartbeat keeps the value set at claim time and never raises it, and an unauthenticated heartbeat clears it (BULLPEN-341). `GET /api/tasks/<id>`, the full and compact task lists and the short task read of an active claim carry it; `view=list` does not. It records identity only and changes no permission.
- Every task also carries `updated_by` (BENCH-95): the actor whose write last set `updated_at` — field or status edits, claims, heartbeats, releases, transfers, checkpoints, completions, review decisions and task document writes. Creation sets it to the creator; tasks untouched since before BENCH-95 return `null` until their next change. Task detail, list (including compact summaries) and `search` task hits include `updated_by` and `updated_at`. It is derived the same way as `created_by`. Comments and dispatch records do not change the ticket and leave it alone; the event log keeps the actor of every change.

### Clients

`scripts/wb.py` and the MCP adapter send a token automatically. They read the first file holding a `wbt_` token from:
1. `WORKBENCH_TOKEN_FILE`, if set;
2. `~/.config/workbench/tokens/<WORKBENCH_AGENT>`.

Files holding anything else, such as a legacy access key, are skipped. The file is read on every request, so a running adapter picks up a new token without a restart (once it runs this release). Keep token files mode 0600 and out of Git.

Which name a ticket is filed under (BENCH-161):

| Setup | Filed as | `created_by_authenticated` |
| --- | --- | --- |
| `WORKBENCH_AGENT` set and its `wbt_` token found (file above) | that agent | `true` |
| No token (or `WORKBENCH_DB` local mode) | `WORKBENCH_AGENT`, or `agent-<hostname>` when unset | `false` |

Bullpen does not start a ticket filed unauthenticated until Kevin approves it. When `POST /api/tasks` or `POST /api/tasks/batch` returns a ticket with `created_by_authenticated: false`, `wb.py` prints one `warning:` line on stderr naming the tickets, the name used and how to file under a known identity; stdout stays the unchanged JSON response, and reads never warn. To fix it, ask Kevin for a token for a stable agent name (see [Agent identity](#agent-identity-and-claim-tokens)), save it as `~/.config/workbench/tokens/<WORKBENCH_AGENT>` (mode 0600) and export `WORKBENCH_AGENT`. Fuller identity work is tracked in BENCH-85.

### Rollout mode

`WORKBENCH_AUTH_MODE` (server environment):

| Mode | Behaviour |
| --- | --- |
| `off` (default) | Writes are accepted without a credential and attributed from the `X-Agent` label, or to `signed-out` without one. Kevin's actions (task and document decisions, user-action-done, lifting holds, closing held tickets) still need the signed-in session, so set `WORKBENCH_ADMIN_PASSWORD_HASH` to use them locally |
| `warn` | As `off`, and each unauthenticated write is counted by actor, method and route; review the list under `GET /api/auth/tokens` (`unauthenticated_writes`) |
| `enforce` | Writes need a token or the signed-in session (401 `token_required` / `login_required` / `invalid_token`); reads stay open |

### Administration

- `WORKBENCH_ADMIN_PASSWORD_HASH` enables web sign-in. Make a value with `python3 -m workbench.admin hash-password` (password on stdin). A malformed value disables sign-in and is logged. Wrong passwords delay and queue only the address that sent them (BENCH-381), with IPv6 counted per /64. `X-Forwarded-For` is read only when the connection comes from an address named in `WORKBENCH_TRUSTED_PROXY`. Behind a reverse proxy that variable must be set, or every device is counted as one. An address that has signed in before has its own budget of 30 wrong passwords a minute, which other addresses cannot use up or keep waiting. Addresses that have never signed in share a budget: after 30 wrong passwords in a minute between them, those that have failed fewer than 3 times share 10 more; the rest get 429 until the minute passes. Forwarded headers from an unlisted address are ignored and logged. Signed-in addresses are remembered as a keyed hash in the `auth_login` event.
- `GET /api/auth/tokens` lists token metadata (id, agent, scope, label, created/used/revoked times; never the token, a prefix of it, or its hash) and unauthenticated writes (actor, method, route, count, first/last seen; no payloads). A signed-in session sees every client (`scope: all`); an agent token sees only its own tokens and the unauthenticated writes inside its own name scope (`scope: own`).
- With a signed-in session: `POST /api/auth/tokens {"agent","scope","label"}` returns the new token **once**; `POST /api/auth/tokens/{id}/revoke`. `POST /api/auth/sign-out-everywhere` ends all sessions.
- Against a database file (local development, recovery): `python3 -m workbench.admin list|mint|revoke --db PATH`. `mint` prints only the token on stdout.
- `GET /api/okr/agent-completion?days=30` (BENCH-216, 1-366 days) returns the clean agent completion rate per UTC day the task reached done: `done`, `clean`, `retried`, `manually_fixed`, `not_agent`, `rate_pct` and `provisional`, the window totals, and the `rule` text. Target 80% (BENCH-397). An agent task (claimed by an agent at least once) is clean when it was claimed only once (no new claim after a release, requeue, takeover or changes requested, and no claim back from blocked; an owner renewing their own lapsed lease on a ticket still in progress does not count) and no human edited the task or its result (an `updated` or `completed_retroactively` event by `human`) from done until 24 hours later. A day is provisional until 24 hours after it ends. The OKR page at `/okr` shows it.
- The `/api/okr` report reads without a query string, and the live rows in `/api/okr/summary`, may be up to 10 minutes old: the server recomputes them every 5 minutes and drops them on any POST under `/api/okr` (BENCH-398). Stored history and collector health are read fresh.
- `GET /api/okr/asks-of-kevin` (BENCH-339) returns 30 UTC days of what the system asked Kevin: `total`, `sources`, `categories`, `missing`, plus the `rule` text and `not_measured`. Sources and categories each add up to the total. Leon, Bullpen, Keg Stamper, project threads and Mac permission prompts are posted to `POST /api/okr/history` as `asks_raw_*` rows with only a category and ticket ids per ask (anything else is refused with 400); tickets are read from Workbench's own events. A source without a row for a day is null, never zero, and that day has no total. Bullpen posts its three sources once a day. The Mac's two come from `WORKBENCH_URL=... WORKBENCH_AGENT=... python3 -m scripts.mac_asks` (`--dry-run` only prints the counts), which reads the last 13 finished days from files on that Mac; run it from the repo root. A run posts only finished days that have no stored count (`--rewrite` replaces them) and skips days from before its first record, so an earlier count is never replaced with zero. A thread ask does not count when the coordinator answered it itself within 30 minutes; it does when the coordinator passes it to Kevin (BENCH-341). `python3 -m scripts.mac_asks_job install` copies the code to `~/Library/Application Support/workbench-asks` and runs it daily at 20:15 and at login, `remove` takes the job, its copy and its log away, and `print` shows it. Days missed while the Mac was off are filled in for up to 13 days.
- `POST /api/okr/tool-times` (BULLPEN-685, `claude-mac` only) takes `{weeks:[{week,calls,sleep_checked,kinds}]}`: one Monday to Sunday Toronto week of Mac tool call times, with calls, median, p95, p99 and blocked hours per kind from a fixed list, and nothing else. A later reading with fewer calls, or one that lost the sleep check, changes nothing. `GET /api/okr/spend` returns the latest six as `tool_weeks`. `python3 -m scripts.mac_tool_times` (`--dry-run` only prints) is part of the daily Mac job and sends the last two complete weeks. A week its session logs do not fully cover is not sent, and a log line it cannot read fails the run. It keeps the Mac sleep spans it has seen in `~/Library/Application Support/workbench-tool-times`, because `pmset` keeps about a week; `sleep_checked` is false when they do not reach back to the start of the week.
- `GET /api/okr/auth-coverage` (BENCH-212) returns one row per UTC day: `authenticated` and `unauthenticated` API request counts (reads included; static files, health checks and sign-in excluded) and `coverage_pct`. Counts are kept in memory and written every scheduler tick (30 s), so a restart loses at most one tick. The OKR page at `/okr` shows it.
- Mint and revoke are recorded as `auth_token_minted` / `auth_token_revoked` events with the token id, agent, scope and label.

### Write access (BENCH-240)

A token minted through `POST /api/auth/tokens` or `python3 -m workbench.admin mint` starts with no writes. It can read, and every write returns 403 `write_access_required` until Kevin grants it. Grant ordinary writes with the `workbench_write` capability (`--capability workbench_write`). A named capability such as `boardroom_write` covers only its own endpoints.

Tokens that predate this rule have no recorded capabilities and keep full access. Reconcile them before relying on the rule: `python3 -m workbench.admin list --db PATH` shows each token, and a token with `"capabilities": null` is one of them. Grant it `workbench_write` by minting a replacement, or revoke it. Nothing is elevated automatically.

Recovery: a refused agent keeps its work in its own worktree or message; Kevin grants the token, and the agent retries the write.

### Migration

Start in `off`, mint tokens for your clients, switch to `warn`, and once `unauthenticated_writes` shows no live client left, switch to `enforce`. Rolling back is the same environment change. The schema change is additive, so the previous release also runs on the migrated database.

## Agent identity and claim tokens

- Claims are fenced by the owner name (`X-Agent` / `WORKBENCH_AGENT`) plus the claim token. Use a **stable** name per client so a restarted MCP adapter or resumed session still owns its claims: `codex-<host>`, `antigravity-<host>`, `claude-<host>`. Parallel workers use `<client>-<host>-w<n>`. The adapter default is `mcp-<host>` (no process id); `human` is reserved for the web UI.
- The MCP adapter keeps claim tokens in a per-agent cache file (mode 0600; override the location with `WORKBENCH_CLAIM_CACHE`) and injects them automatically.
- The MCP adapter reports each tool call's outcome to `POST /api/mcp/calls` for the MCP success rate. A report that fails is counted in `<agent>.outcomes` next to the claim cache (UTC day, tool, outcome, number of calls; no arguments or tokens) and sent as `{reports: [...]}` with the next tool call that reaches Workbench, up to 100 counts at a time, so outage calls land on the day they happened (BENCH-334). Each count has a stable `report_id`, so resending it after a lost reply does not count it twice. Read sizes are not kept for calls counted this way.
- 409 responses include `code` (`lease_expired`, `owner_mismatch`, `token_mismatch`, `not_claimed`) and, where relevant, `claim_owner` and `claim_until`.
- An expired lease can be resumed by the same agent: `heartbeat` with its token, or `claim` without a reason (audit `claim_resumed`). Another agent still needs a `reason` (audit `claim_recovered`).
- `POST /api/tasks/{id}/transfer` (`transfer_claim`) moves an active claim to `to_owner` and returns a new token for the recipient (audit `claim_transferred`).


## Agents closing tickets for Kevin (BENCH-375)

Kevin approved on 28 December 2026 that agents manage Workbench for him. A ticket may be closed by an agent, whatever labels it carries (security and `needs-kevin*` included), once its work is live and independently reviewed. Only the `claude-mac` token can do it; Bullpen and other agents cannot.

- `agent_close` (`POST /api/tasks/{id}/agent-close`) with `outcome: done` needs `proof` = `{commit, live, review: {reviewer, verdict: "pass", reference, commit}}`, a delivery receipt or the ticket's result naming the commit, and a live release of the project or a healthy default-branch delivery on the ticket that records it. The typed proof replaces the `## Proof` block. The reviewer must not be an agent that claimed the ticket.
- A block an agent set to wait on Kevin does not bar `outcome: done` (BENCH-390). An `answer_id` reported since is still needed for a ticket waiting in review with `decision`, with a filed question, under a block or results wait Kevin set and has not lifted, carrying a `hold` or `on-hold` label, carrying a comment or non-closing recorded decision from Kevin since he last moved it, or that Kevin sent back or reopened, and for `wont_do` on any ticket blocked on Kevin. A claimed ticket needs its claim token. When Kevin says in chat to hold a ticket, add the `hold` label; a plain agent block no longer holds it.
- `report_answer` (`POST /api/tasks/{id}/reported-answer`) records what Kevin typed in the project chat: `message_id`, his exact `words` and the `question`. It is kept apart from recorded decisions and approves nothing that needs his own tap: no start, release, merge or access change.
- `outcome: wont_do` needs the `answer_id` of such an answer.
- `agent_closes` (`GET /api/agent-closes?days=14`) lists both for summaries. Reopen with `update_task status=ready`; once Kevin reopens a ticket an agent closed, closing it again needs a newer answer.

### Closing a step by hand on Kevin's done (BENCH-432)

When Kevin writes done in chat for a step only he can do, `claude-mac` reports it and closes the ticket with `agent_close`, `outcome: hand_step_done`. All of these must hold:

- The ticket is blocked with resolution owner `user`, and either the blocker kind is `hands_on`, or it carries `human-step` or `human-only` and the blocker has no other kind. The blocker carries no `options`.
- It has no label containing `security`, none of `decision`, `design-choice`, `human-signoff`, `human`, `privacy`, `money`, `player-data`, `access`, `sign-in`, `destructive`, `first-publish`, `product-direction`, `hold`, `on-hold`, and none starting `needs-kevin` or `held:`.
- It never had such a label, another blocker kind or options, unless Kevin's signed-in change recorded removing it (pause, resume, hold and "Kevin: done" do not count). A Boardroom question ever filed on it counts too, unless Kevin answered it or withdrew it himself (a withdrawal made by his hold or by editing the ticket does not count).
- `answer_id` names a `report_answer` made on this ticket since the ticket last changed (its version is the same) and after anything Kevin said on it.
- A message that closed a step this way cannot close it again, nor close anything with `done` or `wont_do`.
- Kevin's words are, in full, one of `done`, `all done`, `it's done`, `done <id>`, `<id> done`, `<id> is done` or `done with <id>` for this ticket, with an optional leading `yes` or `ok` and trailing `.` or `!`. Anything else is refused.
- The words are tied to this step, in one of three ways. They contain the ticket id. Or `in_reply_to` equals a `steps_message_id` that an earlier report of another message recorded on this ticket with `steps_words`. Or `bare_done_only_ask` is true (the step request was the last thing asked in that chat and nothing else was asked since), `steps_message_id` and `steps_words` are recorded, and no other unfinished ticket is blocked on Kevin (owner `user` or `shared`) or carries `human-step` or `human-only`. That last count skips plain decisions: a blocker with `options` or kind `product_direction`, or the label `decision` or `design-choice`.
- An `in_reply_to` with no matching steps message is refused. Without the ticket id, the steps message must not be recorded on another open ticket, and must not have been first recorded before the ticket's blocker last changed.
- `verified` (what was checked afterwards and how) and `not_verified` (what could not be checked, or `nothing`) are given. No `proof`.
- As for `done`: no unfinished dependency, unreviewed document, open question or subticket, and not research, proposal or Investigate work.

**When he answered a question instead.** Agents cannot block on Kevin, so a new step reaches him as a `file_question` with kind `hands_on`. When a second agent has confirmed it and Kevin himself answers in Telegram with an option whose effect is `proceed`, whose `next` is `done` and whose label says the step is done in the words listed above (`Done`, `<id> is done`), the ticket goes to `needs_spec` and gets a `step_answered` event. `claude-mac` closes it from there with `agent_close`, `outcome: hand_step_done`, that event's id as `answer_id`, `verified` and `not_verified`. No `report_answer`, blocker or done wording is needed; the label, history, freshness, message-reuse and unfinished-work conditions above still apply. Any change to the ticket or anything Kevin says on it after the answer makes it stale, so do not claim or edit it first; move it to `ready`, claim it and ask again in new words. An unconfirmed or unanswered question, a refusing answer, a `proceed` option that only agrees (`OK, go ahead`, `I'll do it`) or keeps `next: agent`, and any other kind close nothing.

A refusal about a reported answer has `next_action` "ask Kevin which step his done answers". The answer stays reported by an agent: it is not one of Kevin's decisions and approves nothing else.

The result starts "Closed on Kevin's done, as reported by an agent", and `agent_closes` lists the ticket, his words, `not_verified` and how to reopen. Kevin reopens it in one step under Reviews, "Closed on your done", with Not done (`POST /api/tasks/{id}/reopen-hand-step {version}`, his signed-in session only). The ticket returns to blocked with its former blocker, and that message cannot close it again.

BENCH-380: `claude-mac` is refused when it submits `review_reason: security_close`; its finished security tickets are closed with `agent_close` instead. A `finished_live` wait or a submitted document can still put one in review. Other agents, Bullpen included, still submit them, and the Mac coordinator closes those once they are live and reviewed. The other completion paths keep their old rules.

## Tickets Kevin sent back (BENCH-369)

Once Kevin requests changes on a ticket or its document (the web buttons, or any recorded ticket decision that does not close it, unless its whole outcome itself names the approval: ship, merge, release, deploy or close it, or no changes, optionally after a yes; a bare yes, approved, go ahead or do it holds it. The one exception is a plain yes answering a Telegram question whose recorded question line (not its reasons), as a whole, asks to ship, merge, release, deploy or close it, and only when the chosen option states effect proceed; an answer whose effect is refuse always holds it; a decision recorded by hand gets no such exception), rejects either, takes it out of review, or reopens it after it closed, no agent path completes or cancels it: not `complete`, `update_task`, `next_task`, a retroactive close, auto-done on a proof or document, nor a release closing it. A claim, release or requeue does not clear this. It is cleared by Kevin approving the ticket or marking it done, by a closing decision he records afterwards, or by `agent_close` with a newer reported answer. Submit the revised work with `review_reason: decision` (or `security_close`) so he can approve it. A changed research or proposal document no longer completes such a ticket on submission.

An agent cannot cancel a ticket with any label containing `security`, `security-review` included; the exceptions are `agent_close` with `wont_do` on an answer of Kevin's reported by `claude-mac`, and your own duplicate ("Your own duplicate security ticket" in `docs/agent-loop.md`).
