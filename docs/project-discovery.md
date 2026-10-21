# Curated projects and Keg migration queue

The original broad filesystem import was cleaned up: **51 unrelated project records and 61 generated migration tickets were removed** after taking a database backup. Repository files were not changed by the cleanup.

**17 project records remain; 7 have deployment migration tickets.** The other records provide context for current sites, local/device work, libraries and agent tooling. Stuj and Claudespace are retained as existing agent projects with no deployment work queued because current use is unconfirmed.

Project selection and deployment eligibility are explicit in `catalog-policy.json`. Filesystem discovery alone does not register a project or authorize deployment. Re-running the importer does not recreate excluded projects or migration tickets for projects without deployment eligibility.

## Deployment queue

| Project | Ticket | Scope |
| --- | --- | --- |
| `jonas-config` | `INFRA-1` | Current Keg and NAS infrastructure; retain existing infrastructure ownership. |
| `kwant` | `KWANT-1` | App registered in the current Jonas service manifest. |
| `overpour` | `POUR-1` | Current Keg-owned NAS app; verify completed migration rather than repeat deployment. |
| `vball-tracker` | `VBALL-1` | App registered in the current Jonas service manifest. |
| `vivisualizer` | `VIVI-1` | App registered in the current Jonas service manifest. |
| `vivoot` | `VIVOOT-1` | Current quiz app with documented NAS deployment and service manifest entry. |
| `workbench` | `BENCH-1` | Current task coordinator being built in this session. |

## Context only — no deployment ticket

| Project | Reason |
| --- | --- |
| `claudespace` | Existing agent project, but current usage is unconfirmed and absent from the current service manifest; no migration queued. |
| `jem` | Current creative site uses Cloudflare; no NAS migration requested. |
| `keg-discord` | Shared client library; no independently deployed service. |
| `keg-watch` | Watch faces and local designer; device and local workflows do not require a NAS service. |
| `kegclaude` | Agent configuration and workspace routing; no server runtime. |
| `kgeng.dev` | Current personal site uses Cloudflare; no NAS migration requested. |
| `matchamap` | Canonical matcha app uses Cloudflare Workers/storage; no NAS migration requested. |
| `partiful-api` | Library used by VBall Tracker; deployed through its consumer. |
| `stuj` | Existing agent project, but current usage is unconfirmed and absent from the current service manifest; no migration queued. |
| `tv-but-better` | Current local TV control/research workspace; no server runtime. |

## Excluded

Legacy AskBots and Brokeraide repositories, interview/practice exercises, old/superseded sites, dormant prototypes, and unrelated reference folders are outside the operational catalog. The machine-readable inventory records the 51 excluded candidates for discovery bookkeeping, without registering them as projects or tasks.

Two Vivisualizer worktrees are grouped under the canonical project. No deployment or source-repository cleanup was run.

## Storage and refresh

The curated catalog is in local `data/workbench.db`; NAS onboarding remains separate. A cleaned, integrity-checked snapshot is saved as `data/backups/catalog-cleaned.db`. Older backups are recovery history, not the current catalog.

```sh
python3 scripts/catalog.py --apply --migration-tasks --database data/workbench.db --report docs/project-inventory.json
```

Once the authoritative API is running, omit `--database` and use its configured URL/credential. Add a project to the explicit policy only when it is actually used; enable its migration flag only when a Keg deployment is applicable.
