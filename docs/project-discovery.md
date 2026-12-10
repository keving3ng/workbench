# Project discovery and the catalog

`scripts/catalog.py` scans a directory of repositories and can register the projects you actually use. Two local files control it. Both are private to your machine and git-ignored by default, because they hold your own project names and paths.

| File | Default location | Override | Example |
| --- | --- | --- | --- |
| Catalog policy: which projects are tracked and which get deployment tickets | `data/catalog-policy.json` | `--policy` or `WORKBENCH_CATALOG_POLICY` | `catalog-policy.example.json` |
| Project inventory: discovery report, also the input of `scripts/import_knowledge.py` | `data/project-inventory.json` | `--report` / `--inventory`, or `WORKBENCH_PROJECT_INVENTORY` | `docs/project-inventory.example.json` |
| Discovery config: project keys, active/legacy/non-service sets, strategy overrides, contract and runbook references | `data/discovery-config.json` | `WORKBENCH_DISCOVERY_CONFIG` | `docs/discovery-config.example.json` |

Filesystem discovery alone never registers a project or authorizes deployment. The policy defaults to excluding everything it does not list, so re-running discovery does not recreate excluded projects or migration tickets for projects without deployment eligibility.

## Workflow

```sh
cp catalog-policy.example.json data/catalog-policy.json   # then edit it
python3 scripts/catalog.py --apply --migration-tasks --database data/workbench.db --report data/project-inventory.json
python3 scripts/import_knowledge.py --apply
```

Once an API is running, omit `--database` and use its configured URL and credential. Add a project to the policy only when it is actually used, and enable its `migration` flag only when a deployment ticket is applicable.
