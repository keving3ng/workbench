## Workbench: tasks, project knowledge, and memory

Workbench is the shared project record. Prefer its MCP tools; for claiming, working, recovering and delivering tickets, call `agent_loop` and follow it (`docs/agent-loop.md` is the normative definition). Without the MCP, use `python3 /path/to/workbench/scripts/wb.py METHOD /api/path [JSON]` against `WORKBENCH_URL`. Never create a second database or claim a failed call succeeded.

At session start resolve the project with `projects` and load `project_context`. If it returns a `page`, read it first; update a line of it before finishing only if your work made it wrong or added a lasting rule. Workbench knowledge may be historical: check current code, Git status and the repo's own instructions before acting.

Capture explicitly requested coding work as tickets (`work_type` planned, experimental, research or proposal). New tickets start `ready`; `needs_spec` only when an agent would have to guess what to build, `blocked` with a reason when waiting on the user, P3 for wanted-but-not-now. Search before creating. Save durable facts with `save_document` `kind=memory` (update, don't duplicate; no credentials or transient status). Plans, proposals and research are project documents; approval is not permission to implement. Keep task state and memory in Workbench, not TODO/ROADMAP/memory files in repos. Record a dated promise ("check this on 3 Jan") or a job that runs outside Workbench with `save_follow_up`.

Read a ticket with `task` (short by default) and fetch omitted parts or links only when you need them. Write typed comments (`decision`, `finding`, `handoff`, `review`, `note`; `activity` for progress), set `next`/`waiting_for`, and give each link a `when`. Put long material in a linked document.

Keg owns deployment and infrastructure: read `~/code/jonas-config/docs/KEG-WORKBENCH-CONTRACT.md`, pass WORKBENCH_TASK_ID and a unique KEG_AGENT, never send claim tokens to Keg, and record job/release IDs, image, URL and health evidence.

**Standing release expectation:** a ticket that changes a live runtime is done only when the change is pushed to origin's default branch (main/master), deployed through the service's approved route (Keg, CI, Cloudflare or another documented one) and health-checked. This is pre-authorized; don't ask per ticket. Release only the scoped change: never include unrelated dirty work or discard/stash user edits; if it can't be isolated, stop and record the blocker. Research, proposals and docs need no deploy. Projects with status paused or archived are on hold: don't claim or deploy them.
