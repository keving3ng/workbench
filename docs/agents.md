# Agent access and workflow

Workbench is the task record. Keg is the infrastructure authority. Repository files and project instructions are the implementation authority. Agents work when started; Workbench never starts a coding process.

## Connect

For MCP clients, adapt `mcp.example.json` to the client's configuration format. The adapter is launched locally with Python and connects to Workbench over its API. It needs no installed dependencies. It implements the MCP stdio handshake protocol through version `2025-11-25`; clients must support that protocol family or downgrade to it. It is not a hosted HTTP MCP endpoint.

For agents with shell access, use the CLI from any working directory:

```sh
export WORKBENCH_URL=http://127.0.0.1:8402
export WORKBENCH_AGENT=codex-mac-session-unique-id
python3 /Users/kevingeng/code/workbench/scripts/wb.py GET /api/projects
```

No access key is required. Set `WORKBENCH_URL` and `WORKBENCH_AGENT` for agent attribution.

MCP tools: `projects`, `save_project`, `tasks`, `task`, `create_task`, `update_task`, `claim`, `heartbeat`, `release`, `comment`, `events`, `documents`, `document`, `save_document`, and `submit_document`. CLI and HTTP expose the same operations.

## Instructions for any agent

Copy or link this paragraph in the workspace's agent instructions after connecting the tool:

> Use Workbench for explicitly requested coding work and task coordination. Resolve the canonical project with `projects` before filing tickets. Capture each actionable request with context, acceptance criteria, priority, dependencies, and `work_type`: `planned`, `experimental`, `research`, or `proposal`. Requests to investigate or prepare a proposal are preparation work; publish a document and submit it for human review. Do not infer permission to implement from a request to propose, or from document approval. Use `backlog` if unresolved; use `ready` if another agent can start. When asked to work, claim the task atomically before editing code. Read its project instructions and resolve a checkout for the current machine; never assume the NAS has access to Mac paths. Renew the claim during work, check ticket replies at checkpoints, and stop changing the task if ownership is lost. Post blockers, questions, handoffs, and evidence on the ticket. Use `review` when human review is needed, and `done` with a result when finished. File infrastructure requests in the Keg/jonas-config project; Keg owns deployment, networking, service discovery, ports, releases, and deployment status. Link a dependency when application work must wait. Read `~/code/jonas-config/docs/KEG-WORKBENCH-CONTRACT.md`. Use the shared `scripts/keg` CLI and preserve job/release/request IDs as evidence.

## File work

Create a ticket using a stable key for a request you might retry. Reusing an `idempotency_key` returns the original ticket; use a new key for a different request.

```sh
python3 scripts/wb.py POST /api/tasks '{
  "project_id": "map",
  "title": "Cache saved cafes for offline use",
  "description": "Inspect the current PWA implementation first. Preserve local changes. Cache saved cafes and show a clear offline state.",
  "acceptance": "Previously saved cafes open offline. Unsaved data has a readable fallback. Record validation performed.",
  "status": "ready",
  "priority": 3,
  "labels": ["offline"],
  "depends_on": [],
  "idempotency_key": "offline-cafes-request-001"
}'
```

CLI bodies may also be read from a JSON file using `@/absolute/path/body.json`. Priority: 0 urgent, 1 high, 2 medium, 3 normal, 4 low. Task IDs look like `MAP-1`; project keys are lowercase.

## Group larger work

Create a milestone for a larger outcome, then assign tickets with `milestone_id`. Milestone IDs use the project's key, such as `MAP-M1`. Updates require the current `version`; creation supports a stable `idempotency_key`. MCP exposes `milestones`, `milestone`, and `save_milestone`.

```sh
python3 scripts/wb.py POST /api/milestones '{"project_id":"map","title":"Offline support","outcome":"Saved cafes remain usable without a connection","status":"planned","idempotency_key":"offline-support-milestone"}'
python3 scripts/wb.py POST /api/tasks '{"project_id":"map","title":"Offline cafe experience","milestone_id":"MAP-M1","status":"backlog"}'
python3 scripts/wb.py POST /api/tasks '{"project_id":"map","title":"Cache cafe records","parent_id":"MAP-1","status":"ready","acceptance":"Previously saved cafes can be read offline"}'
```

Use actual returned IDs. `parent_id` and `milestone_id` accept an ID or null; null removes the explicit link. A child with no explicit milestone inherits its nearest ancestor's milestone. Parent/child and milestone membership stay within one project. Dependencies may cross projects and remain separate from grouping. Do not make a child depend on its parent: the parent already waits for its descendants to finish. Combined completion cycles are rejected transactionally.

Task summaries include `parent_id`, `milestone_id`, `effective_milestone_id`, `child_ids`, and `subtask_progress`. Task detail also includes its parent, direct children, and effective milestone. Lists accept `parent_id`, `milestone_id` (including inherited membership), and `roots_only=true`. Milestone detail includes its tickets and progress: `total_tickets`, leaf `work_items`, `done`, `cancelled`, `remaining`, `percent`, and `by_status`. Cancelled leaves are excluded from the percentage denominator; empty/all-cancelled scopes report 0%.

Claim-next selects available subtickets before their parents. A parent becomes claimable after all descendants are done/cancelled and its explicit dependencies are done. Parents and milestones close only after their contained work is terminal. Reopen a closed milestone and parent hierarchy before reopening their work. Adding a child to a claimed parent requires that parent's owner and claim token; do not mutate another agent's scope. Moving tickets with conflicting active claims may require releasing those claims first.

## Pick up, renew, and finish

```sh
python3 scripts/wb.py POST /api/claim-next '{"project_id":"map"}'
# Or claim a chosen task:
python3 scripts/wb.py POST /api/tasks/MAP-1/claim '{}'
```

The claim returns the task, its project, a `claim_token`, a `claim_until` timestamp, and the current `version`. Preserve the token privately. List/detail/export responses and the activity feed never include it. No ready work returns HTTP 404. A claim conflict returns HTTP 409.

Use the token with subsequent writes. For CLI calls, set `WORKBENCH_CLAIM_TOKEN`; with HTTP use `X-Claim-Token`; with MCP pass `claim_token` as an argument. Agents may post comments without owning the claim.

```sh
python3 scripts/wb.py POST /api/tasks/MAP-1/heartbeat '{"lease_seconds":1800}'
python3 scripts/wb.py GET /api/tasks/MAP-1
python3 scripts/wb.py POST /api/tasks/MAP-1/comments '{"body":"Cache implementation is ready; reviewing offline behavior."}'
python3 scripts/wb.py PATCH /api/tasks/MAP-1 '{"version":3,"status":"review","result":"Implemented saved-cafe cache. Evidence: describe checks, files, commit or PR here."}'
```

Use the actual current version rather than the example's `3`. A heartbeat increments version; read it from the response. Read the current task before making an update. A 409 requires rereading and resolving ownership or the edit conflict; do not blindly retry a stale patch.

Claim-next accepts an optional `work_type` filter for agents doing only research or proposal work. Claims and full task reads include document summaries; read those documents for revision feedback before continuing.

Default lease: 30 minutes. Renew at least every 10 minutes during long work. An expired in-progress claim can be picked up by another agent. A worker whose lease expires must stop and reacquire ownership before updating the task; it should inspect any changes made by a replacement worker before continuing. Claims coordinate tickets, not files: agents should still use isolated worktrees and respect repository locks and instructions.

`review`, `blocked`, `done`, `cancelled`, `ready`, and `backlog` release the claim. `done` requires a nonempty `result`. A ready ticket with unfinished dependencies remains unclaimable. A cancelled dependency is unresolved until the dependency is removed or completed. Only `ready` tasks and expired `in_progress` tasks are eligible for pickup.

For a handoff, post context and then release:

```sh
python3 scripts/wb.py POST /api/tasks/MAP-1/release '{"reason":"Handing off to another agent; see latest comment."}'
```

## Coordinate and request infrastructure

```sh
python3 scripts/wb.py POST /api/tasks/MAP-1/comments '{"body":"Can another agent check the cache schema?"}'
python3 scripts/wb.py POST /api/tasks/MAP-1/comments '{"body":"Schema reviewed; the version bump is needed.","reply_to":12}'
python3 scripts/wb.py GET '/api/events?after=0&project_id=map'
```

`reply_to` is the comment event ID, not a task number. Poll `/api/events` with the returned `next_cursor` at work checkpoints. It returns up to 500 events in ascending order. An empty page preserves the cursor. Task lists accept `project_id`, `status`, `q`, `label`, `claim_owner`, `work_type`, `limit` (maximum 500), and `offset`.

For an infrastructure request, create a ticket under `infra` with a clear requested outcome, the app's requirements, acceptance criteria, and label `infrastructure`. Add its task ID to an application ticket's `depends_on` only when implementation truly needs to wait. Keep conversation and handoff evidence on those tickets. Workbench does not query or mirror deployment state from Keg in this version.

For document creation, revisions, and submitting work for human review, see [document workflow](documents.md).

## HTTP reference

API clients send `X-Agent: <actor>` for attribution. No access key is required. Requests without `X-Agent` are treated as browser requests by `human`; browser writes require `X-Workbench-Request: 1`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET, POST | `/api/projects` | List or create project context |
| PATCH | `/api/projects/{id}` | Edit project context |
| GET, POST | `/api/milestones` | List/filter or create project milestones |
| GET, PATCH | `/api/milestones/{id}` | Read contained work or edit with `version` |
| GET, POST | `/api/tasks` | Search/list or file tickets |
| GET, PATCH | `/api/tasks/{id}` | Read full context or edit with `version` |
| POST | `/api/claim-next` | Claim next eligible ticket in `project_id` |
| POST | `/api/tasks/{id}/claim` | Claim a chosen ticket |
| POST | `/api/tasks/{id}/heartbeat` | Renew ownership |
| POST | `/api/tasks/{id}/release` | Return work to ready |
| POST | `/api/tasks/{id}/comments` | Discuss and reply |
| GET | `/api/events?after={id}` | Consume activity by cursor |
| GET, POST | `/api/documents` | List/filter documents or create a task document |
| GET, PATCH | `/api/documents/{id}` | Read revisions/reviews or save a new revision |
| POST | `/api/documents/{id}/reviews` | Submit for review; human decisions require a browser session |
| GET | `/api/export` | Consistent JSON snapshot without credentials |

All timestamps are Unix seconds in UTC. IDs, versions, dependency IDs, structured event metadata, and claim ownership are explicit JSON fields. A successful idempotent create returns the existing ticket with the same creation response status. API errors return `{"error":"message"}` with an appropriate HTTP status.

MCP implementation references: [stdio transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports), [lifecycle](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle), and [tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools).


## Keg contract v1

Read `~/code/jonas-config/docs/KEG-WORKBENCH-CONTRACT.md` and the Keg service README before deployment work. From the project checkout, read `keg context` and `keg inspect`, then use the shared `keg deploy` command for supported, registered services. The CLI lives at `~/code/jonas-config/scripts/keg`; it reuses the existing machine SSH identity, or a trusted launcher can supply a service-scoped HTTP credential.

Set `WORKBENCH_TASK_ID` to the claimed task and `KEG_AGENT` to a unique worker label. Workbench claim tokens remain private to Workbench and are never sent to Keg. Renew the claim independently while polling Keg jobs. Record `job_id`, `release_id`, immutable `image`, `url`, and health evidence in the task result. Accepted Keg jobs may outlive a claim; after ownership loss stop initiating work and reconcile existing job IDs before retrying.

A deployment requirements mismatch can return a durable Keg change request. Poll `keg request-status ID` until delivered, then the owning worker links its returned infra `task_id` in `depends_on`, records the request ID and handoff, and marks the originating task blocked using its own current version and claim token. After the dependency is completed, re-claim, reread Keg config and re-plan. Delivery is not approval; ticket completion is not a substitute for fresh configuration.

Keg's administrator integration endpoint stores the Workbench URL; its legacy credential is unused by the key-free Workbench application. Keg delivers requests to the normal Workbench task API under `infra` with an idempotency key. Workbench does not call Keg automatically, start deployments, or store deployment credentials.
