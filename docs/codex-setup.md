# Natural Codex use and project knowledge

Use one global instruction entry point and one MCP connection. Codex supports global `~/.codex/AGENTS.md` and user-level MCP settings, so every repository does not need a duplicate workflow. The installer also adds the same block to the existing shared workspace router file, preserving its AGENTS.md/CLAUDE.md symlinks and project-specific rules.

Official references: [AGENTS.md loading](https://developers.openai.com/codex/guides/agents-md), [MCP configuration](https://developers.openai.com/codex/mcp).

## Install

The shared Codex configuration now targets the populated NAS Workbench. To install it on another approved host:

```sh
cd ~/code/workbench
python3 scripts/configure_codex.py --apply
```

This preserves existing instructions/settings, creates backups, and installs a managed instruction block plus a Workbench MCP entry. Restart Codex to load it. Before NAS onboarding, the adapter can read an explicitly selected local SQLite database without a server; local writes are frozen once the onboarding snapshot is finalized.

Once Keg has deployed and verified the authoritative service, switch clients to its actual URL:

```sh
python3 scripts/configure_codex.py --apply \
  --url https://workbench.example.test \
  --connect-ip <your-server>
```

Remote mode removes the local DB setting. It never silently falls back to a local database when the service is unavailable. Other agents can use the same MCP adapter, CLI or HTTP API.

## Expected behavior

At the start of a project session, the agent resolves its project, loads `project_context`, and reads relevant memories/documents. It files explicitly requested tasks, claims work before acting, renews claims, and leaves evidence. It saves durable facts with `save_document` and `kind=memory`, using optimistic versions to revise existing knowledge. New plans, task tracking, proposals, decisions and session handoffs belong in Workbench. Root bootstrap and project-specific agent rules remain local.

Workbench memories are explicit project knowledge shared across agent products. The setup does not edit Codex's internal memory databases or depend on undocumented memory file behavior.

## Repo documentation import and cutover

`import_knowledge.py` imports tracked prose documents and documentation artifacts from the curated projects. Projects without Git use their explicit source workspace instead. Dependency directories, agent skill/config directories, runtime data, credentials and generated data are excluded. Imported content retains source path, Git revision, working-copy change flag, hash and immutable content revision. Explicit checkbox task lists preserve completed items as historical done records and unfinished items as `needs_spec`; no source checklist becomes ready deployment work.

```sh
python3 scripts/import_knowledge.py --inventory /path/to/project-inventory.json --apply
```

Use this only before freezing the onboarding database, or against a deliberately selected staging database. It does not write other repositories. The local import manifest is `data/knowledge-import.json`. Repeated imports do not create duplicate documents, artifacts or task items; independent Workbench edits require conflict resolution. Files that begin with a cutover pointer are listed as skipped, including any text added below the pointer, so importing again after a cutover leaves the Workbench documents unchanged.

Source cutover is separate and checks the deployed copy before changing local files:

```sh
python3 scripts/cutover_sources.py --apply \
  --url https://workbench.example.test
```

It verifies all candidate source hashes and live canonical document contents before writing, retains source-byte backups, and replaces eligible prose with Workbench pointers. Bootstrap, README, agent instructions, skills and runbooks remain local. Any local edit or live-content mismatch stops the cutover. It does not commit or push changes.
