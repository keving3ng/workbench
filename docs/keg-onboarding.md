# Deployment requirements

This document describes what Workbench needs from whatever runs it. Deployment configuration, networking and releases are owned outside this repository.

| Requirement | Value |
| --- | --- |
| Runtime | Python 3.11+; the container uses Python 3.13 Alpine |
| Container recipe | Root `Dockerfile`; no build arguments or package installation |
| Start command | `python -m workbench` |
| Container listen address | `0.0.0.0` |
| Container port | `8402/TCP` |
| Persistent directory | `/data`, writable by UID/GID `1000:1000` |
| Persistent files | `workbench.db`, `workbench.db-wal`, `workbench.db-shm`, and `backups/` |
| Health/readiness | Unauthenticated `GET /readyz` or `GET /healthz`; HTTP 200 with `{"status":"ok","service":"workbench","version":1}`; includes a DB query |
| Configuration | Set through environment variables; see `.env.example` and the Authentication section of `docs/agents.md` |
| Outbound network access | `api.github.com` when `GITHUB_ACTIONS_READ_TOKEN` is set |
| Replicas | One instance; use a local SQLite-compatible filesystem |

All data (tasks, documents, immutable revisions, review history, memories and artifact bytes) lives in the SQLite database. No additional storage service or port is required. Older schema versions migrate in place at startup; back up populated databases before an application update.

Persist all of `/data`. Prepare ownership for UID/GID 1000 if you use a host bind mount. Do not put the database on an SMB/NFS share; SQLite WAL requires local filesystem locking.

`python scripts/backup.py` (with `DATA_DIR=/data` in the container) writes timestamped, integrity-checked SQLite backups under `/data/backups/`. Workbench has no scheduler, so schedule it externally. See the README for restore steps.

Release check: after the health check passes, `GET /api/okr/summary` (`python3 scripts/wb.py GET /api/okr/summary`) must show `collector.github_read` as `ok`. It is one real read of GitHub Actions runs, made by the collector when the process starts, with the token it already has. `null` means collection is off or the read has not finished; an error name means the read failed.

The schema is initialized at startup, so there are no ordering dependencies. SIGTERM stops the process; writes use SQLite transactions. Request logs contain the method and path only, without request bodies, query strings, authorization headers or claim tokens.

The root `keg.json` lists the minimal build inputs (`Dockerfile`, `workbench/`, `docs/agent-loop.md`, `scripts/backup.py`) and the container port, health path and persistence flag. Local data is not part of the build.
