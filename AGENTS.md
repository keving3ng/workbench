# Workbench

Personal project and task coordination for humans and coding agents. Python 3.11+ standard library, SQLite, and static HTML/CSS/JS. Runtime entry: `python3 -m workbench`. Agent API and workflow: `docs/agents.md`.

## Boundaries

- Keg in `~/code/jonas-config` owns deployment configuration, discovery, ports, networking, releases, and deployment status. Do not add deployment tooling, Compose config, a service registry, or infrastructure execution to Workbench.
- Keg contract: `~/code/jonas-config/docs/KEG-WORKBENCH-CONTRACT.md`. Use the shared Keg CLI/API for deployment; `keg.json` is the local build allowlist. Deployment state remains owned by Keg, but runtime implementation tickets are not complete until the approved live release and health evidence are recorded. Keep application requirements current in `docs/keg-onboarding.md`.
- Workbench stores project checkout context. It does not mount repositories, execute task text, launch agents, or hold repository/SSH credentials.
- Infrastructure requests are ordinary tickets in the Keg project. Use cross-project dependencies when needed.

## Catalog scope

- A directory or Git repository existing under `~/code` does not establish that the project is used or should be deployed.
- `catalog-policy.json` is the explicit tracking and migration allowlist. Default to excluding unselected projects. Keep legacy client work, exercises and inactive prototypes out of the operational queue.
- Project context may be useful without a deployment task. Create Keg migration work only for the selected deployable services; preserve external hosting and local/device/library boundaries.

## Implementation

- Keep claims, task changes, document revisions, review decisions, and their audit events in one SQLite transaction.
- Work types are `planned`, `experimental`, `research`, and `proposal`; they are independent of task status.
- Documents use immutable content revisions and optimistic versions. Decisions apply to a specific submitted revision; new content invalidates current approval.
- Agents submit documents for human review. Do not expose agent approval tools or automatically launch implementation on approval. Requesting changes requeues the task.
- Preserve optimistic version checks and claim-token fencing. Do not expose claim tokens in list/detail/event/export responses.
- Agent comments are permitted on tasks owned by other agents; task edits require ownership while claimed.
- Bump `MCP_SCHEMA_VERSION` in `workbench/schema_version.py` whenever an MCP tool or tool argument is added, removed or renamed; running adapters use it to tell agents to reload.
- Avoid runtime dependencies unless a concrete need warrants one.
- Keep data, generated keys, and client credentials out of Git and container build contexts.
- HTTP tests use an in-memory socket stub. Local environment restrictions may prevent starting a real server or reaching Jonas; report those limitations honestly.

## Using Workbench itself

Follow `config/agent-instructions.md` for task capture and project memory. Knowledge API/model: `docs/project-knowledge.md`. Global Codex setup and repo-doc cutover: `docs/codex-setup.md`. NAS onboarding with the populated database is priority one (BENCH-1 / INFRA-2). Never report the intended hostname as deployed without live Keg/health evidence.
