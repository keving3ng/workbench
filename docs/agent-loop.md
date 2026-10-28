# Workbench agent-ticket loop

Workbench is the shared task record; repository instructions govern implementation,
and Keg or the documented service owner governs releases. This guide supplements
the current user instructions, repository `AGENTS.md`/`CLAUDE.md`, and any
coordinator skill. It does not grant permission to expand the requested scope.

## Intake and routing

- At session start use `projects` to resolve the canonical project, then
  `project_context` and the relevant memory/document IDs. Inspect the checkout,
  current Git state, and project instructions before acting.
- Capture explicitly requested work after searching for an equivalent ticket.
  Use clear acceptance criteria, the appropriate `work_type`, and a stable
  idempotency key. Set `ready` only when actionable; keep unresolved ideas in
  `backlog`. A proposal or research request does not authorize implementation.
- Agree on non-overlapping project or ticket lanes when coordinators coexist.
  Claims fence individual tickets, not coordinators, repositories, files, or
  accepted deployment jobs. Serialize overlapping source and release scopes.

## Claim, work, and handoff

1. Read the task and its dependencies, then use `claim` atomically before any
   edit. Keep the returned claim token private and renew it with `heartbeat`
   during long work (at least every ten minutes). Read the latest version before
   updating. Stop initiating work if the lease is lost; reconcile repository
   changes and accepted jobs before another worker takes over.
2. Work in a task-specific Git worktree from the current verified base. Preserve
   unrelated changes; transfer only relevant partial work after inspecting it.
   Never reset, stash, or discard another person's edits to prepare a release.
3. Record progress and questions on the task. If work must wait, use a structured blocker
   with a cause, reason, resolution action, and owner. Search for an
   existing upstream task before creating a dependency; link its ID when it
   must finish first. Route Keg deployment capability gaps through Keg requests.
4. Record the result with concrete evidence: changed scope, checks, commit, and
   any release IDs. Use `review` when a human decision is required. Submit
   research and proposals for review; approval alone does not authorize
   implementation. Use `done` only after the acceptance criteria are met.

## Dispatch and model selection

- Each coordinator runs one worker at a time, including planning and
  implementation. A P0 is next after the active worker's handoff; it does not
  preempt that worker. The worker claims first; only then does the coordinator
  record one actual dispatch for that claim and phase.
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

## Delivery and the next scan

- Commit and push each completed change to the project's canonical remote using
  its normal workflow. Deploy only the scoped change to the service's approved
  owner. Runtime work is not `done` until the exact pushed commit is live and
  healthy. Record the commit, immutable image, job, release, URL, and health
  evidence when applicable. A queued build or plan is not a live release.
- For Keg, read its context and service configuration first, use the documented
  build/plan/deploy route, and poll accepted jobs. Pass the Workbench task ID and
  a unique Keg agent label; never send a Workbench claim token to Keg. Preserve
  data and verified recovery paths. Keep runtime work in progress or blocked if
  the scoped release cannot be completed safely.
- Documentation-only, research, and proposal work does not need a runtime
  deployment; state that in the result and push completed repository changes.
- After a ticket completes, inspect blocked dependency tasks and requeue those
  whose prerequisites are done and whose dependency blocker is resolved.
  Rescan for eligible work in the assigned lane. If idle, check again hourly;
  stop when the user pauses or ends the coordinator.
