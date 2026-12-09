# Workbench

Workbench is a ticket ledger and MCP server that coding agents claim work from. It tracks projects, tickets, claims with renewable leases, review gates, documents, and milestones in a single SQLite file. Agents reach it through an MCP adapter, a CLI, or a JSON HTTP API; a small web UI covers reading and reviewing.

It is written in Python 3.11+ using only the standard library, with no runtime packages and no build step. To try it, run `python3 -m workbench` from the repository root and open `http://127.0.0.1:8402` (details under "Run locally" below).

This is a personal homelab project, built for one person's agents and servers. It is shared as-is under the MIT license. Expect rough edges, and some docs refer to the author's own deployment.

A small, self-hosted task coordinator for personal coding projects and agents. Tell an agent what you want done; it records actionable tickets in the right project. A working agent claims a ticket, reads its project context, leaves questions and handoffs on the ticket, and records the outcome.

**Workbench is deployed at https://workbench.keglab.dev through Keg. The NAS database is authoritative; local staging remains frozen.** Workbench has no deployment client, service registry, port allocator, networking manager, release manager, or agent executor. The Keg integration contract is available at `~/code/jonas-config/docs/KEG-WORKBENCH-CONTRACT.md`; onboarding and release execution are separate tracked work.

## What it does

- Projects with a stable key, repository URL, checkout paths by machine, and agent instructions.
- Tickets with work types (planned, experimental, research, proposal), descriptions, acceptance criteria, priorities, labels, results, and dependencies, including dependencies across projects.
- Project milestones for larger outcomes, nested parent/child tickets, inherited milestone membership, and progress based on leaf work items.
- Project documents and memories, with optional task links, Markdown reading/editing, immutable revisions, provenance, review decisions, and binary artifact storage.
- Ready (default) → In progress → Review → Done; Needs spec, Blocked and Cancelled when needed.
- Atomic pickup, renewable leases, expired-claim recovery, and version checks to prevent conflicting edits.
- Ticket conversations with replies, agent attribution, handoffs, and a cursor-based activity feed.
- A small web UI for reading, filing, editing, and reviewing tasks.
- JSON REST API, a portable CLI, and an optional stdio MCP adapter. Python 3.11+ standard library only; no runtime packages or build step.
- SQLite persistence, online backups, and credential-free JSON exports.

Agents pick up work when started. Workbench does not launch agents or run repository code. An agent uses the checkout available on its own machine, or clones the repository itself under its normal permissions.

## Run locally

```sh
cd ~/code/workbench
python3 -m workbench
```

Open `http://127.0.0.1:8402`. Reads need no credential. Writes are attributed from a credential: agent bearer tokens, or Kevin's web sign-in. Locally the mode defaults to `off`, so header attribution still works; see [Authentication](docs/agents.md#authentication-bench-85).

`npm run dev` is an optional alias; npm is not required. `HOST`, `PORT`, and `DATA_DIR` configure the local process. The default host is loopback.

## Connect agents

See [natural Codex setup](docs/codex-setup.md), [project knowledge and artifacts](docs/project-knowledge.md), and [agent setup and workflow](docs/agents.md). Agents can use any of:

1. MCP: configure the local adapter using [the example](mcp.example.json).
2. CLI: `python3 /absolute/path/to/workbench/scripts/wb.py GET /api/projects`.
3. HTTP: `Authorization: Bearer <agent token>` plus `X-Agent`.

Set `WORKBENCH_URL` and a useful `WORKBENCH_AGENT` name in the agent's environment. The shared Codex MCP is configured against the NAS URL. `WORKBENCH_CONNECT_IP=<your-server>` optionally supplies the private connection address while TLS still verifies the hostname. Explicit local database mode never becomes an automatic fallback.

To discover all projects under `~/code`, including nested repositories and source projects without Git:

```sh
python3 scripts/catalog.py
```

Discovery inventories directories, then `catalog-policy.json` selects the projects actually tracked. Add `--apply` to register those selected projects through the API after starting Workbench. `--migration-tasks` creates tickets only for projects explicitly marked for Keg migration in that policy. Unlisted projects are excluded, and Cloudflare sites, local/device tools, and libraries do not get NAS deployment tickets. Existing project records are preserved, worktrees are grouped under their main checkout, and stable idempotency keys prevent duplicate migration tasks.

For offline task capture before the first deployment, use `--apply --database data/workbench.db`. This writes the same domain model directly to the local persistent database, with a backup before import. It does not enqueue Keg jobs. Use `--root` and `--machine` on a different workstation. The discovery report distinguishes active apps, external hosting, devices, libraries, archives, and folders without an independent project.

The completed workspace inventory and ticket map are in [project discovery](docs/project-discovery.md).

## Research, experiments, and proposals

Work type describes intent; status describes progress. Existing tickets default to `planned`. Use `research` to investigate a question, `experimental` for a bounded spike, and `proposal` when you want recommendations to review later.

Agents attach Markdown documents to tasks and submit them for review. Open **Review queue** for one-at-a-time task and document decisions across projects. Submitted documents are grouped with their task; the queue shows progress, supports previous/next navigation and filters by review type and project. Each decision moves to the next pending queue item and the current position is preserved in the URL. Open **Documents & reviews** to browse document history, select historical revisions, and see prior decisions. Approve, request changes, or reject with feedback; rejecting a task cancels it, while rejecting a document records a terminal decision on that exact revision. Requesting changes returns the task to ready for an agent. Saving new content creates a draft revision and requires a new review; previous decisions stay attached to their original revisions.

Approving a document records your decision. It does not create or start implementation work. **Complete this task** closes the preparation task once all its documents have received final decisions; any implementation should be filed separately as planned work. See [document workflow](docs/documents.md) for API examples and review behavior.

## Milestones and subtickets

Use **Milestones** for a larger feature or outcome within a project. Each has a description, desired outcome, optional target date, and status: planned, active, done, or cancelled. Add tickets from its detail view, or assign existing tickets in the task editor. Filter the task list by milestone.

Use **Add subticket** on a ticket to break work into smaller pieces. Tickets can nest, and children inherit the nearest ancestor's milestone unless explicitly assigned another milestone in the same project. Parent and milestone links provide navigation in the web UI. Agents can use the same structure through REST, CLI, or MCP.

Progress counts leaf work items, so parents and their children are not counted twice. Cancelled work is excluded from the completion percentage. Parents cannot close while any descendant remains open; milestones cannot close while assigned work remains open. Agents pick up unfinished subtickets before their parents. Dependencies remain explicit ordering constraints, and combinations of dependencies and parent relationships cannot create completion cycles.

## Infrastructure work through Keg

Keg owns infrastructure configuration and deployment. Register `jonas-config` as a project (the catalog uses key `infra`). Agents file infrastructure requests there as ordinary tickets. Application tickets can depend on those tickets. Include the requested change, constraints, acceptance criteria, and the Keg contract or command once supplied. Keg agents can claim the request and discuss it on the ticket; deployment facts come from Keg.

Workbench's onboarding requirements are in [the Keg handoff](docs/keg-onboarding.md). The root `keg.json` declares the minimal build inputs and app requirements. Deployment uses the shared `~/code/jonas-config/scripts/keg deploy` command; Workbench does not implement a deployment client or Compose configuration.

## Data and operations

SQLite lives at `DATA_DIR/workbench.db`, with WAL enabled and foreign keys enforced. Data and credentials are ignored by Git and excluded from the container image.

```sh
python3 scripts/backup.py
python3 scripts/wb.py GET /api/export > /private/path/workbench-export.json
```

The backup uses SQLite's online backup API and checks integrity. To restore, stop the process, preserve the existing data directory, replace `workbench.db` with the backup, and remove the old database's `-wal` and `-shm` files before restarting. JSON export is portable reference data; SQLite backup is the supported restore format.

Schema version 6 adds persistent task completion timestamps after the milestone and P0–P3 migrations. Existing done tickets are backfilled only from explicit completion audit events; unknown completion dates remain null and use a labeled last-update fallback for ordering. Existing data migrates on normal startup; take a backup before updating a populated installation. The frozen NAS onboarding snapshot remains schema 3 and is not migrated in place. Documents, memories, revision history, artifacts and milestones live in the same SQLite database and are included in backups and exports.

Reads are open to the local network. Writes carry a credential-derived actor and `created_by_authenticated`, and `WORKBENCH_AUTH_MODE=enforce` rejects writes without one (see [Authentication](docs/agents.md#authentication-bench-85)). `human` is reserved for the signed-in web UI and is refused as an agent name. Ticket contents and repository paths should be treated as private. Workbench provides no public sharing or per-user permissions.

## Checks

```sh
python3 -m unittest discover -s tests -v
node --check workbench/static/app.js
```

The tests cover concurrent claims, lease fencing and recovery, dependency cycles, conflicting edits, idempotent capture, comment threads, backups, HTTP routing, key-free access, browser write protection, work types, document revisions, human review, and migration from the original schema. HTTP tests exercise request parsing in memory without opening sockets.
