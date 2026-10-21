# Priority-one Workbench NAS onboarding

**The populated instance is running at https://workbench.keglab.dev.** Keg restored
the frozen database and private key into `keg-workbench-data` before the first
launch. Initial live counts and artifact bytes matched the manifest exactly.
The original staging database stays frozen. Read onboarding task `INFRA-2` in the
NAS service for status/evidence and the remaining worker handoff; do not use the
old local database as a live tracker.

Global Keg and Workbench MCP connections have been installed and tested from their
actual configuration. Already-running clients need an MCP reload or new session to
discover them. Shell Operation not permitted is an execution-network denial;
prefer the configured host-managed MCP rather than assigning a special worker.

## Preserved recovery snapshot

- Source writes are frozen to prevent divergence.
- Snapshot: `data/onboarding/workbench.db` (SQLite online backup, integrity and foreign keys checked).
- Private credential: `data/onboarding/access-key`; never paste or commit it.
- Manifest: `data/onboarding/manifest.json`; verify the snapshot SHA-256, schema, row counts and artifact digests.
- Descriptor: `keg.json`; no local data is part of its build allowlist.

| Data | Count |
| --- | --- |
| projects | 17 |
| tasks | 31 |
| documents | 234 |
| document_revisions | 239 |
| document_reviews | 0 |
| artifacts | 4 |
| events | 295 |
| memories | 37 |

## Restore/cutover procedure (retain for recovery)

1. Use the configured Keg MCP connection and read the shared contract and current Keg context. If MCP is unavailable, the shell needs host permission to connect to Jonas; `Operation not permitted` occurs before authentication. No special worker identity is required. Register Workbench with container port 8402, `/readyz`, persistent `/data` UID/GID 1000 and secure cookies for HTTPS.
2. Keg owns the explicit data restore. Its administrator-only first-launch restore (`keg restore data/onboarding`) validates the manifest and refuses an existing service container or nonempty destination. Use it only for a new, empty recovery destination before accepting shared writes; never rerun onboarding against the live populated volume.
3. Restore the private key separately. Do not copy the local `agent-backend.json` freeze marker to the NAS.
4. Deploy through Keg and verify the actual assigned URL, private DNS, TLS, authenticated API/UI, row counts and file bytes.
5. Configure Keg → Workbench integration privately for project infra. Record config revision, job/release IDs, image, URL, health and restore evidence.
6. Switch Codex/MCP clients to URL/token-file mode with `scripts/configure_codex.py --apply --url https://workbench.keglab.dev --token-file /private/path/to/key` from a session permitted to write global config. Leave the local source frozen.
7. Read INFRA-2 and BENCH-1 in the authoritative service for completed onboarding evidence. Subsequent application changes require their own task and Keg release; they must reuse the populated volume.

Global Codex settings now point both MCP connections at the shared services. The installers preserved and backed up existing settings without changing sandbox or approval policy. The source cutover helper verifies every eligible file against the live service before changing it.

The preserved snapshot is schema 3. Current application code adds schema 4 milestones and task hierarchy during normal startup on the restored database. Preserve the original snapshot and credential; do not migrate the frozen source in place. Verify preserved row counts and artifact bytes after migration; the new milestones table should initially be empty.
