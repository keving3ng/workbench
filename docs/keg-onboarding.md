# Workbench → Keg onboarding handoff

Onboarding completed through INFRA-2 and BENCH-1. Future releases use the existing populated `keg-workbench-data` volume; never repeat the onboarding restore. Keg owns deployment configuration, service discovery, assigned host ports, networking, releases, and deployment status. This document describes application requirements only. Contract v1 is available at `~/code/jonas-config/docs/KEG-WORKBENCH-CONTRACT.md`; the shared command is `~/code/jonas-config/scripts/keg deploy`. Workbench onboarding remains separate from catalog/task discovery.

| Requirement | Value |
| --- | --- |
| Service name | `workbench` |
| Runtime | Python 3.11+; container uses Python 3.13 Alpine |
| Container recipe | Root `Dockerfile`; no build arguments or package installation |
| Container architecture | Standard Linux Python image; suitable for Jonas amd64 |
| Start command | `python -m workbench` |
| Container listen address | `0.0.0.0` |
| Container port | `8402/TCP`; Keg assigns any host mapping |
| Persistent directory | `/data`, writable by UID/GID `1000:1000` |
| Persistent files | `workbench.db`, `workbench.db-wal`, `workbench.db-shm`, and `backups/` |
| Health/readiness | Unauthenticated `GET /readyz` or `GET /healthz`; HTTP 200 with `{"status":"ok","service":"workbench","version":1}`; includes a DB query |
| Required external secrets | `WORKBENCH_ADMIN_PASSWORD_HASH` (optional until web sign-in is wanted; pbkdf2 hash, never the password) |
| Required container environment | Dockerfile sets `HOST=0.0.0.0`, `PORT=8402`, `DATA_DIR=/data`; Keg sets `COOKIE_SECURE=1` and `WORKBENCH_AUTH_MODE` (`off`, `warn` or `enforce`; default `off`) |
| Outbound network access | None required by the service |
| Repository/Docker access | No repository mounts, Docker socket, SSH credentials, or execution permissions required |
| Replicas | One service instance; use a local SQLite-compatible filesystem |

Work types, Markdown documents, immutable revisions, and review history are stored inside the existing SQLite database (schema version 4). Standalone memories/documents and artifact bytes also live in SQLite. No additional storage service, secret, or port is required. Existing schema version 1/2/3 databases migrate in place; back up populated databases before an application update.

Reads need no credential. Writes are attributed from agent bearer tokens or the web sign-in session (BENCH-85, docs/agents.md Authentication). Tokens are stored hashed in `workbench.db`. Old `access-key` files are unused and need not be removed from the volume.

Persist all of `/data`, including the existing database and backups. Prepare ownership for UID/GID 1000 if Keg uses a host bind mount. Do not put the database on an SMB/NFS share; SQLite WAL requires local filesystem locking.

A packaged online-backup command is `python scripts/backup.py`, with `DATA_DIR=/data` in the container. It writes timestamped, integrity-checked SQLite backups under `/data/backups/`. Keg can schedule that command and copy backups off the NAS under its own policy. Workbench has no scheduler. See README for restore steps.

No startup ordering dependencies or database services are required. The service initializes its schema at startup. Standard SIGTERM stops the process; writes use SQLite transactions. Workbench logs the request method and path, without request bodies, query strings, authorization headers, access keys, or claim tokens.

## Contract v1 and onboarding

The root `keg.json` allowlists only `Dockerfile`, `workbench/`, `docs/agent-loop.md`, and `scripts/backup.py`, and declares container port 8402, `/readyz`, and persistent storage. The guide is included so the packaged MCP adapter can read the same maintained instructions as a local adapter. The allowlist excludes local data, the generated access key, and the discovery database. Keg assigns the host mapping and `workbench.keglab.dev`.

The initial populated snapshot has already been restored and verified. Keep the local staging database frozen and deploy subsequent application releases against the existing NAS volume.

Register the service through Keg, prepare `/data` for UID/GID 1000, deploy through the shared command, and supply the assigned URL to agent clients. Configure `POST /api/integrations/workbench` in Keg with the reachable Workbench URL and a minted `keg-config` agent token. The `infra` project must exist; Keg's queued requests are delivered to Workbench's normal idempotent task API. Record any resulting infrastructure work in the Keg project. Workbench will continue to coordinate ordinary tickets and cross-project dependencies; it will not implement a parallel deployment path.
