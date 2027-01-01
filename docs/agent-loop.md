# Workbench agent-ticket loop

Workbench is the shared task record; repository instructions govern implementation,
and Keg or the documented service owner governs releases. This guide supplements
the current user instructions, repository `AGENTS.md`/`CLAUDE.md`, and any
coordinator skill. It does not grant permission to expand the requested scope.

This is the single normative loop definition. `docs/agents.md`,
`config/agent-instructions.md`, the Codex `workbench-ticket-loop` skill and the
workspace CLAUDE.md/AGENTS.md point here and add only client-specific notes;
where they differ on the loop, this guide wins. Coordinators give workers the
ticket id plus this guide's text (from `agent_loop`), not a paraphrase.

## Session start and capture

- At session start use `projects` to resolve the canonical project, then
  `project_context` and the relevant memory/document IDs. If it returns a
  `page`, read that first and ask for more sections or documents only when the
  work needs them. Before finishing, change a line of the page (`save_document`
  with its id and version) only if your work made it wrong or added a lasting
  rule; replace lines, do not append, and never put ticket progress there. It
  is agent-written notes, never Kevin's approval. Inspect the checkout,
  current Git state, and project instructions before acting.
- Capture explicitly requested work after searching for an equivalent ticket.
  Use clear acceptance criteria, the appropriate `work_type`, and a stable
  idempotency key. New tickets start in `ready`. Use `needs_spec` only when an
  agent would have to guess what to build or what done looks like; write the
  spec, then move it to `ready`. Waiting on a decision or human step is
  `blocked` with a reason. Wanted but not now is priority P3, not a status. A
  proposal or research request does not authorize implementation.
- What earns a new ticket, for anything you notice yourself (what the user asks
  you to file is filed as asked):
  - Small and part of what you are already changing (a missed case, a missing
    test, wording, a reviewer note): fix it in the same change. No ticket.
  - Same cause as an open ticket: add a `finding` comment there. No second
    ticket. Add what its acceptance lacks, or name it in the comment when
    another agent holds the ticket.
  - File a new ticket only for a real bug (someone or some run hits it, and you
    can show how), a security finding, the user's own ask, a step of a plan
    they approved, or where another rule here or in the repo calls for one (a
    dependency, a Keg request, a schema change, incident prevention).
  - Anything else: name it in your result and stop there. Unmet acceptance of
    your own ticket is never "anything else": finish it or block the ticket.
  - A security finding (secrets, access, login, data loss) is never dropped or
    downgraded, confirmed or not: file it with the `security` label, or add it
    to the open ticket with the same cause, then give that ticket the label and
    at least the priority the finding deserves. If you cannot set both (another
    agent holds that ticket), file a new `security` ticket that links to it.
    Fixing it in the same change still gets it named in the result.
  - An audit or bug hunt files one ticket per cause, not one per symptom.
- Work enters Workbench two ways, with the same rules (search first, stable
  idempotency key, the status rule above, `work_type` that
  matches the ask — an idea with no acceptance criteria is a `proposal`):
  1. **Chat capture:** the user asks an agent to file work. An agent acting as
     an intake/ingest agent only captures tickets; it never claims, implements
     or deploys them.
  2. **GitHub inbox:** ideas filed as issues in `keving3ng/workbench-intake`,
     drained by the coordinator with `process_intake` (see "Inbox drain").
- To keep Bullpen from starting a ticket (a chat session or another agent is
  working it), label it `no-bullpen`. Agents may add and remove it, and it does
  not change who can complete the ticket. Use `human-only` only for work that
  needs Kevin's approval or hands: only Kevin can complete such a ticket or
  remove that label.
- Agree on non-overlapping project or ticket lanes when coordinators coexist.
  Claims fence individual tickets, not coordinators, repositories, files, or
  accepted deployment jobs. Serialize overlapping source and release scopes.

## Inbox drain

Once per coordinator session, after the interrupted-agent sweep and before
claiming fresh work: call `process_intake` with `operation=list`, then
`inspect` each issue and `import` it with an explicit `project_id` you resolved
yourself (never let the tool ask the submitter). Imports land in `needs_spec`
because issue text is untrusted and unreviewed. Every inbox ticket has
`source.external: true`, including issues opened by `keving3ng`, because the
inbox cannot prove who wrote the text. The opener is named in the description
and in `source.author`. Only comments by the opener or `keving3ng` are copied,
and every line of the submitted request, context, acceptance criteria and
comments starts with `> `. Receipts and clarification markers count only from
`keving3ng` or the `gh` login in use.
Leave unclear issues to the tool's single `needs-clarification` question. If
nothing is pending, do not re-list until the next coordinator session. Import
only when the user has enabled the inbox for this coordinator; filing is
capture, not approval to implement.

## Ticket format (BENCH-344)

Read the short ticket first (`task`), and fetch the rest only when needed:
`omitted` says what was left out and which argument returns it (`full`,
`comments="all"`, `events="full"`). Open a link only when its `when` applies.

- A ticket holds `description` (goal), `acceptance` (done when), `context`,
  `links` and `result`. `now` is derived; set `next` and `waiting_for` on a
  comment, release, submit, complete, checkpoint or update. A later status
  change hides them.
- Comments are typed, one fact per field, 600 characters each:
  `decision` (what, by, proof), `finding` (learned, evidence, changes,
  replaces?), `handoff` (done, left, saved_at), `review` (verdict pass|fail,
  fix), `note` (to, do). Progress and automatic notes are
  `type="activity"` (kind, text); default reads skip them.
- A decision by Kevin counts only from a recorded decision or his own review.
  A `decision` comment naming him reads as reported by its author. Open
  questions go in a blocker.
- `links` are `{target, when, summary}`: a ticket id, DOC id, URL or path.
  `summary` is required for a URL or path. Longer material goes in a linked
  document; its first paragraph is what links show.
- A `proposal`, `research` or `decision` document that misses its sections
  is saved and answered with `template`; revise it to match. Kevin's words go
  only as quote lines under `Reported from Kevin`, never mixed with yours.
- `linked_from` lists tickets that link here and documents whose text names it;
  `cited_for` is when the link's writer said the link matters.
- A comment or ticket write that does not fit is refused, changes nothing and is
  saved as an activity entry. (`WORKBENCH_STRICT_SCHEMA`: `1` in the Dockerfile
  refuses every misfit, `comments` refuses only comments and answers other
  misfits with `schema_warnings`, unset only warns.) Propose a format change
  with a ticket in project `bench` labelled `schema-change`.
- After a refusal, fix the named fields and send the write again; `example`
  shows a complete value that fits. Never repeat the same write unchanged.
- Four rules agents often miss:
  - A blocker needs `check_after` or one of `resolution.task_id`,
    `resolution.condition`, `resolution.user_action`, `resolution.options` or
    `resolution.url`.
  - A `done` result on any ticket that is not `research` or `proposal` work
    needs a `## Proof` block with all seven lines: `change:`, `slop:`,
    `tests:`, `red/green:`, `ui:`, `live:`, `not verified:`. A line that does
    not apply is `n/a: <reason>`, never left out or a bare `n/a`. Lines with
    other names do not count. This also holds for a ticket without code.
  - Only a claimed ticket can move to `waiting_for_results`. Claim it first; if
    it is `blocked`, move it to `ready`, then claim.
  - `next` and `waiting_for` are at most 300 characters each. Longer detail goes
    in a comment or a linked document.
- A saved agent write that returned `schema_warnings` is also recorded as a
  `schema_warning` event (actor, ticket, operation, field and expected value for the
  first 20 warnings, and the full `warning_count`; a field name that is not an identifier is stored as
  `[unrecognized field]`, and the dashboard's project activity skips these
  events).
  Count would-be refusals with `audit` and `event_type=schema_warning`
  (`GET /api/audit?event_type=schema_warning&limit=100`), following
  `next_before` to the last page (`compact=false` shows the fields). A batch is one event with no ticket. The
  unfiltered audit leaves these events out. The event is kept off the
  ticket's own history: the ticket id is in its body.

## Claim, work, and handoff

1. Read the task and its dependencies, then use `claim` atomically before any
   edit. The MCP adapter caches the claim token per task for your agent
   identity and supplies it to `update_task`, `heartbeat`, `checkpoint`,
   `release`, `record_delivery` and `transfer_claim`, so you never need to copy
   it; keep any token you do see private. Renew with `heartbeat` during long
   work (at least every ten minutes). Read the latest version before updating.
   On a 409 read its `code`: `lease_expired` means call `heartbeat` (or
   `claim` the task again) to resume your own claim; `owner_mismatch` means
   another agent owns the task, so stop; `token_mismatch` or `not_claimed`
   means claim first. Coordinators hand a claim to a worker with
   `transfer_claim(id, to_owner)` instead of claim-then-release.
   A worker hands work back to its coordinator with `transfer_claim` (the
   ticket stays `in_progress` and out of the queue); `release` returns it to
   `ready`, or with `to_status=blocked` and a structured blocker parks it.
   `wb.py` shares the same claim-token cache. To take back a ticket one of
   your named lanes (`<agent>-<lane>`) claimed, transfer it to yourself as
   the lane: `wb.py --as <agent>-<lane> POST /api/tasks/{id}/transfer
   '{"to_owner":"<agent>"}'`; the new token lands in your own cache.
   Comments on another agent's claimed ticket need no token.
   **Resume from blocked (BENCH-137):** moving a claimed ticket to `blocked`
   (by `release` or `update_task`) drops the claim. Once the blocker is
   resolved (for example Kevin tapped the deploy approval), the agent that
   parked it calls `claim` (`POST /api/tasks/{id}/claim`) with a `reason`.
   The ticket returns to `in_progress` under a new claim, its blocker is
   cleared, and a `claim_resumed` event records who resumed it, why, and the
   old blocker. Finish as usual with `done` or `review`. Do not close it with
   `retroactive_reason`. The claim is refused with the usual 409 when another
   agent asks, when an unfinished dependency still blocks the ticket, or when
   anyone else changed its status after the block (for example a human
   requeued it and blocked it again). When the blocker's owner was `user` or
   `shared`, the claim should also send `off_kevin_list` (see below).
   **One claim per ticket (BENCH-397).** A second claim counts against
   "Agent tasks finished clean" and often costs a whole run. Claim when you
   start building, never to reserve a ticket. When the only thing left is a
   release, record the delivery and park the ticket once, outside `bullpen`
   with a `finished_live` wait so it closes itself; Bullpen tickets are closed
   by the release job. Do not claim again only to close: the Mac
   coordinator's `agent_close` needs no claim.
2. Work in a task-specific Git worktree from the current verified base. Preserve
   unrelated changes; transfer only relevant partial work after inspecting it.
   Never reset, stash, or discard another person's edits to prepare a release.
3. Record progress and questions on the task. If work must wait, use a structured blocker
   with a cause, reason, resolution action, and owner. Search for an
   existing upstream task before creating a dependency; link its ID when it
   must finish first. Route Keg deployment capability gaps through Keg requests.
4. Marking a task `done` needs your active claim; for work finished without a
   claim, send `retroactive_reason` (audited as `completed_retroactively`).
   Only proposal, research and decision documents gate `done`; memories and
   notes attached to a task never block it.
5. Record the result with concrete evidence: changed scope, checks, commit, and
   any release IDs. Leave the work through one of four exits (BENCH-145):
   - **done**: acceptance criteria met, result with the Proof block.
   - **blocked, owner agent**: merged but not live yet (cause `release`),
     or stay `in_progress` until the release lands.
   - **ask Kevin**: call `file_question` while you hold the claim. A second
     agent checks it, then he gets one question at a time. Agents cannot set
     blocker owner `user` or `shared`. To take a ticket that already waits on
     him off his list yourself, send `off_kevin_list` with his answer word for
     word and its message id (`answer`), the live and reviewed proof (`live`),
     or why nobody needs to answer any more (`withdrawn`) (BENCH-391).
   - **closing for Kevin (BENCH-375):** the Mac coordinator may close held
     tickets with `agent_close` and record his chat answers with
     `report_answer`; list every one in the summary to him (`agent_closes`).
     See `docs/agents.md`. The Mac coordinator never submits `security_close`
     (BENCH-380): keep the ticket in progress or blocked until it is live and
     reviewed, then `agent_close` it. A question for Kevin goes to him in the
     chat (`report_answer`) or through `file_question` (BENCH-309).
   - **Kevin says done (BENCH-432):** for a step only he can do, check what you
     can, then `report_answer` with his words, the message that gave him the
     steps and the message he replied to, and `agent_close` with
     `hand_step_done`, `verified` and `not_verified`. If refused because the
     answer is not tied to the step, ask him which step his done answers.
     Conditions are in `docs/agents.md`. A step you asked him about with a
     `hands_on` question closes the same way once he chooses a `proceed`
     option labelled `Done` with `next: done`: use the ticket's `step_answered` event id as `answer_id`, without
     claiming or editing the ticket first.
   - **review**, only with `review_reason`: `decision` (put the question and
     options in `reason`), `security_close` (security-labelled tickets) or
     `proposal_review` (the ticket's document is submitted).
   A review submission without `review_reason` is refused unless the server
   verifies it for done. Research, proposal and `Investigate:` tickets: file
   the follow-up tickets that earn one ("What earns a new ticket" above), then `submit_document`; the ticket completes and the
   document's review stays Kevin's gate. Approval alone does not authorize
   implementation. A ticket stuck in review whose submitter is unknown or idle
   for 24 hours may be withdrawn or completed by any authenticated agent
   (not `security_close`); a superseded ticket is cancelled with resolution
   `superseded` and the superseding ticket id in the reason.
   A deploy-only or ops close writes `n/a: <reason>` (naming the merged PR that
   carried its own proof) for the `slop:`, `red/green:` and `ui:` Proof lines;
   `live:` is never `n/a` once a delivery is recorded.
   `result` must be one text string. Send it in the same call that finishes the
   ticket: `complete` (done) or `submit_for_review` (review, auto-done when
   verified), which send the cached claim token for you (BENCH-195); there is no
   separate save step. Every 403 or 409 names `next_action`: do that, do not
   guess another path. Agents never approve. A child ticket may finish (`review` or `done`) after its parent is done
   and the parent stays done; only reopening a closed child needs an open parent.

## Your own duplicate security ticket (BENCH-442)

Kevin approved on 30 December 2026 that an agent may close a duplicate security
ticket it filed itself. Call `update_task` with `id`, `version`,
`status: "cancelled"` and `cancellation: {"resolution": "duplicate",
"reason": "Duplicate of <original id>"}`. The reason names exactly one other
existing ticket. All of these must hold, or the ticket waits for Kevin:

- You filed it with your agent token, you send that token now, and nobody else
  has edited its text or labels.
- The original is another ticket that is not done or cancelled, and it carries
  every held label (`held_for_human`) of the duplicate. Labels that hold nothing,
  such as `no-bullpen`, may differ.
- The only labels of the duplicate that keep a ticket with Kevin are `security`,
  `security-core` and `security-review`. Any other one refuses, even if it
  contains `security` (`security-hold`, `needs-kevin-security`), and so does any
  `needs-kevin*` or `held:` label, `hold`, `money`, `privacy`, `access` and the
  rest of the labels `workbench/hand_step.py` keeps for him.
- No ticket that depends on the duplicate is in a status other than `ready`,
  `blocked`, `done` or `cancelled`: it would stop waiting. `ready` and `blocked`
  ones move to the original.
- Kevin has not filed, edited, moved, commented on or held it, and was never
  asked about it: no question, recorded decision or reported answer, no time
  blocked on him or waiting on him, no review and no document on it.
- No ticket's history records it as the original of a duplicate, even one since
  reopened.

Only Kevin changes the `cancellation` of a cancelled ticket that has a held label
or was closed as a duplicate. The original is not changed. The cancellation and
its reason stay in the ticket's history, and Kevin can reopen it. If the original
is cancelled later, the duplicate stays cancelled; reopen it if the problem is
still open.

## Interrupted-agent sweep and resume

Run this sweep at the start of every coordinator or worker scan, before
claiming fresh work:

1. Call `interrupted_tasks` (`GET /api/tasks/interrupted`). It returns
   `in_progress` tickets whose lease expired, plus stalled P0/P1 claims, ordered
   by priority with the last recovery checkpoint (`worktree_path`, `git_branch`,
   `last_commit_sha`, `progress_summary`, `step`). The Workbench UI marks the
   same tickets with an amber "Agent stalled / lease expired" badge and a
   Recovery checkpoint panel.
2. Take the highest-priority interrupted ticket before new ready work. `claim`
   it with a `reason`; the response carries the checkpoint. If you would rather
   leave it for another agent, a human (or you) can re-queue it with the UI's
   "Resume / Re-queue task" button, which returns it to `ready` and keeps the
   checkpoint.
   Over MCP, re-queue an expired claim with `update_task` (`status=ready`,
   current `version`; no token is needed once the lease has expired).

3. Inspect the on-disk worktree named by the checkpoint: `git status`, `git
   log` from `last_commit_sha`, and the branch diff. Preserve every existing
   edit. Verify the checkpoint against reality; it is a hint, not proof.
4. Resume in that worktree from the recorded step instead of restarting. If the
   worktree is missing or unusable, say so in a comment and recreate it from the
   last pushed commit.
5. While working, `checkpoint` after every commit or push and before any
   long-running command (build, deploy, large test run); it records progress
   but does not renew the lease. Heartbeat every 5–10 minutes, not more often
   than every 2 minutes. A claim that keeps heartbeating with no comment,
   checkpoint, update or delivery for 45 minutes is listed by
   `interrupted_tasks` as `no_progress` for a human to check (it is not
   claimable by others).
6. Record a dispatch for the recovery claim as for any other claim.

## Critical bugs

- A blocking bug in an important surface (Workbench or any service the user names) is filed, not hot-patched: search first, then
  create a `P0` ticket (`status=ready`, labels `bug` and `p0`, title starting
  `P0:`) with the exact error, reproduction, acceptance criteria including a
  regression check and live verification, and an idempotency key derived from
  the bug.
- A ready P0 is dispatched next in its lane once the current worker hands off;
  it does not preempt a running worker or relax claim, worktree or release
  rules. It is done only when the fix is pushed to the default branch and
  verified live.

## Dispatch and model selection

- Each coordinator runs one worker at a time, including planning and
  implementation. A P0 is next after the active worker's handoff; it does not
  preempt that worker. The worker claims first; only then does the coordinator
  record one actual dispatch for that claim and phase.
- Spawn workers with minimal context: no full-history fork. Give the worker
  only the ticket id and the `agent_loop` output; it reads the ticket itself.
- Use **medium reasoning effort for every model and phase**. Choose from models
  actually available. The mid tier is the default for nearly all planning and
  implementation, including most complex work. An efficient tier is suitable
  for bounded, well-specified tasks. Skip a separate plan when the approach and
  acceptance are clear; plan only to resolve a real design or safety unknown.
- Reserve the top tier for roughly the top 5% of genuinely exceptional
  high-end work: exceptional reasoning difficulty or irreversible,
  high-blast-radius risk. Prefer a narrow question or review after a mid-tier
  attempt; use the top tier only when a mid-tier attempt has stalled or been
  wrong, or an error risks irreversible loss or a security boundary. Do not
  escalate for missing access, environment failures, task size, volume, P0
  priority, or an ambiguity that a user can answer.
- Record complexity, whether a separate plan is needed, the recommended model
  for each phase, and the rationale on the ticket. Keep recommendations distinct
  from actual `record_dispatch` events. Planning and implementation are
  sequential, and each claim has at most one successful worker dispatch.

## Capacity budgeting and slate planning (10 points / 3-hour window)

- Plan work in blocks of configurable duration (default: 3 hours).
- Goal: Target completing approximately 10 points of total complexity per 3-hour window.
- Priority-first ordering: Always sort eligible ready tickets by priority first (`P0` > `P1` > `P2` > `P3`).
- Slate assembly: Assemble a slate of ~10 points of work for the window. Undershooting 10 points is acceptable if remaining candidate tasks do not fit cleanly.
- Capacity packing: When close to the cap (e.g. sitting at 9 points), the coordinator or agent may pull in a lower-priority task (a P2 or P3 ticket with complexity 1) to fill out the remaining capacity.
- Cap ceiling & P0 limit override: The planned slate must not exceed 10 points unless one or more P0 tickets are present in the slate. P0 tickets can override the complexity limit at the agent's discretion.
- Slate announcement in audit log: When the implementer agent decides on its slate of work for the window, it must announce and log it in the Workbench audit log using the `record_slate` MCP tool (or `POST /api/slates`). The announcement records the planned `task_ids`, `total_complexity` points, `time_budget_hours` (default: 3), and optional `rationale`. These announcements appear in the audit log and can be filtered on the audit log page by activity type `slate`.

## Delivery and the next scan

- Commit and push each completed change to the project's canonical remote using
  its normal workflow. Runtime work counts as pushed only when the deployed
  commit is on `origin/<default branch>` (main/master); a side-branch push does
  not count. `record_delivery` rejects a non-default `branch` unless you send
  `non_default_branch_reason` (e.g. an intentional preview deploy). If the push
  to the default branch is rejected, rebase and push again before deploying;
  never deploy the side branch instead. To correct a receipt after the ticket
  is done or in review (for example health was `unknown` at the time), the
  agent that last held the claim, or a human, calls `record_delivery` again
  without a token; the new receipt is appended and the old one stays in the
  audit log. Serialize releases of the same service
  (Keg per-service release lock: INFRA-25). Deploy only the scoped change to the service's approved
  owner. Runtime work is not `done` until the exact pushed commit is live and
  healthy. Record the commit, immutable image, job, release, URL, and health
  evidence when applicable. A queued build or plan is not a live release.
- For Keg, read its context and service configuration first, use the documented
  build/plan/deploy route, and poll accepted jobs. Pass the Workbench task ID and
  a unique Keg agent label; never send a Workbench claim token to Keg. Preserve
  data and verified recovery paths. Keep runtime work in progress or blocked if
  the scoped release cannot be completed safely.
- Workbench's MCP tool list is fixed when an MCP session starts. If a tool
  call says the Workbench schema is newer than the adapter (or a tool you
  expect is unknown), ask the user to reload the Workbench MCP server; do not
  route around it with curl, `wb.py` or the web UI. After deploying a Workbench
  change that adds or alters tools, tell the user to reload MCP in running
  sessions. Argument errors name the offending field and the accepted set.
- After a rollback or an outage, file it with `save_incident` (when, what broke,
  cause, prevention tickets), after `search_content` for an earlier one.
- Documentation-only, research, and proposal work does not need a runtime
  deployment; state that in the result and push completed repository changes.
- After a ticket completes, inspect blocked dependency tasks and requeue those
  whose prerequisites are done and whose dependency blocker is resolved.
  Rescan for eligible work in the assigned lane.
- Idle rule: when nothing is claimable, or your slate for the window is full,
  post one short status line and end the turn (or goal). Do not re-query task
  lists within the same window. To wait, call `wait_for_work` (long-poll, up
  to 300 s) once instead of polling `tasks`/`task`; if it returns
  `found=false`, end the turn and back off 5 → 15 → 60 minutes between checks.
  While a Keg job is the only pending item, poll only that job's status. Stop
  when the user pauses or ends the coordinator.
