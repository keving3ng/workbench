# Workbench

Personal project and task coordination for humans and coding agents. Python 3.11+ standard library, SQLite, and static HTML/CSS/JS. Runtime entry: `python3 -m workbench`. Agent API and workflow: `docs/agents.md`.

## Boundaries

- Keg (the external deployment system) owns deployment configuration, discovery, ports, networking, releases, and deployment status. Do not add deployment tooling, Compose config, a service registry, or infrastructure execution to Workbench.
- Use the shared Keg CLI/API for deployment; `keg.json` is the local build allowlist. Deployment state remains owned by Keg, but runtime implementation tickets are not complete until the approved live release and health evidence are recorded. Keep application requirements current in `docs/keg-onboarding.md`.
- Workbench stores project checkout context. It does not mount repositories, execute task text, launch agents, or hold repository/SSH credentials.
- Infrastructure requests are ordinary tickets in the Keg project. Use cross-project dependencies when needed.

## Catalog scope

- A directory or Git repository existing under `~/code` does not establish that the project is used or should be deployed.
- The catalog policy (`data/catalog-policy.json`, example in `catalog-policy.example.json`) is the explicit tracking and migration allowlist. Default to excluding unselected projects. Keep legacy client work, exercises and inactive prototypes out of the operational queue.
- Project context may be useful without a deployment task. Create Keg migration work only for the selected deployable services; preserve external hosting and local/device/library boundaries.

## Implementation

- Keep claims, task changes, document revisions, review decisions, and their audit events in one SQLite transaction.
- Work types are `planned`, `experimental`, `research`, and `proposal`; they are independent of task status.
- Documents use immutable content revisions and optimistic versions. Decisions apply to a specific submitted revision; new content invalidates current approval.
- Agents submit documents for human review. Do not expose agent approval tools or automatically launch implementation on approval. Requesting changes requeues the task.
- Preserve optimistic version checks and claim-token fencing. Do not expose claim tokens in list/detail/event/export responses.
- Agent comments are permitted on tasks owned by other agents; task edits require ownership while claimed.
- MCP tool surface changes need a `MCP_SCHEMA_VERSION` bump; `tests/test_mcp.py` (snapshot test) enforces it.
- No comments or docstrings in code, tests, scripts, CSS, HTML, YAML or the Dockerfile (AGENTCONFIG-47). Rewrite the code until it needs no explanation; a reason or shortcut goes on the ticket. Exempt: shebang lines, generated files, the vendored `tools/slopkit/` copy, and Markdown. `scripts/check_comments.py` enforces it in `npm test`.
- Avoid runtime dependencies unless a concrete need warrants one.
- Keep data, generated keys, and client credentials out of Git and container build contexts.
- HTTP tests use an in-memory socket stub. Local environment restrictions may prevent starting a real server or reaching the deployment host; report those limitations honestly.

## Testing

- Test behaviour through public interfaces (HTTP routes, MCP tools, `Store` methods), not private helpers, mocks or exact markup/CSS/copy.
- One test per behaviour or branch. Before adding one, check that no existing test already covers it; extend that test or use `subTest`/a table instead of copy-paste.
- No tests for trivial getters, constants, or framework/library behaviour.
- Regression tests name their bug or ticket in the test or class name (for example `test_bench_91_...`).
- A new test must fail without the change it guards; check that before committing.
- Contract tests stay: MCP tool contracts, claims and leases, auth, idempotency, migrations, and claim-token redaction.
- `python3 tools/slopkit/slop.py check` (the slopkit ruff ratchet against `slop-baseline.json`; install ruff with `pip install -r scripts/requirements-dev.txt`; `slop.py fix`, `baseline --tighten` and `report --by-rule` are in `tools/slopkit/`; the kit copy and `ruff.toml` are changed only by Kevin) runs first in `npm test`, then `scripts/check_imports.py` (no nested imports, no store cycles), then `scripts/check_status_writes.py` (every write of a ticket status is listed in `scripts/status_writes.json` with the route it finishes a ticket through, BENCH-422), then `scripts/check_comments.py` (no comments), then `scripts/check_js.py` (static JS rules and layout ratchet against `scripts/js_baseline.json`; JS tests `require()` the `workbench/static` module under test and never read `app.js`), then `scripts/check_tests.py`, which rejects shadowed duplicate test methods and caps total test cases and lines. The caps are one fixed baseline plus 10%, rounded up (BENCH-230: 706 cases and 14651 lines, so 777 and 16117); do not raise them per change. Hitting a cap means trimming duplicates or folding cases into a `subTest` table.

### Adding or removing a test (BENCH-230)

- Before adding a case, cite the existing test that comes closest (`file:Class.test_name`) and say why it does not already cover the behaviour. "Existing coverage is enough, no new test" is an acceptable outcome when you cite it.
- A new regression test needs a distinct failure through a public interface: show it red on the parent commit (or against a scratch copy with the fix reverted, never by editing shared state) and green on the branch.
- Prefer folding near-duplicates into one `subTest` table over deleting them; delete only exact duplicates. Before folding, check each row guards its own branch (BENCH-230 example: the `RemoteDisconnected` row in `test_surface_bugs.py` fails alone when `mcp.py` catches `OSError` before `HTTPException`).
- Leave security, auth, approval and contract tests as they are, even when they look alike, unless an equivalent public-interface test is cited.
- Check runtime and flakes with `python3 scripts/run_tests_parallel.py tests --durations 15`, run more than once.

## Using Workbench itself

Follow `config/agent-instructions.md` for task capture and project memory. Knowledge API/model: `docs/project-knowledge.md`. Global Codex setup and repo-doc cutover: `docs/codex-setup.md`. Never report the intended hostname as deployed without live Keg/health evidence.

## Code Review Rules

Reviewers (Gauntlet, Codex, humans) enforce these on every diff. Nested `AGENTS.md` files add rules for their folder.

Blockers (request changes):

- `npm test` fails, or a check ceiling or baseline (`scripts/check_tests.py`, `scripts/js_baseline.json`, `slop-baseline.json`) is loosened without a stated reason in the same commit.
- Claim-token fencing or optimistic version checks are bypassed, or a claim token appears in a list, detail, event or export response.
- A claim, task change, document revision or review decision and its audit event are written outside one SQLite transaction.
- An agent can approve documents, implementation launches automatically on approval, or authentication, claim gating or the move to Ready is weakened.
- The MCP tool surface (names, arguments or descriptions) changes without a `MCP_SCHEMA_VERSION` bump.
- A schema change does not migrate an existing database in `Store.__init__`, or has no migration test.
- Deployment tooling, Compose config, a service registry or infrastructure execution is added (Keg owns it), or Workbench starts mounting repositories, running task text, launching agents or holding repository/SSH credentials.
- Data, generated keys, secrets or client credentials are committed or reach the build context (`keg.json`).
- A new runtime dependency without a concrete need named on the ticket.
- Comments or docstrings outside the exemptions above.
- `tools/slopkit/` or `ruff.toml` is changed by anyone but Kevin.

Tests expected:

- A behaviour change or bug fix comes with a test through a public interface (HTTP route, MCP tool, `Store` method, or a `workbench/static` module required from node) that fails without the change.
- Regression tests carry the ticket in the test or class name (`test_bench_91_...`).
- No duplicate tests: extend the existing test or use `subTest`/a table. No tests of private helpers, mocks, exact markup/CSS/copy, trivial getters or library behaviour.
- Contract tests (MCP tool contracts, claims and leases, auth, idempotency, migrations, claim-token redaction) are not deleted or weakened.

Not blockers (comment only): naming and style preferences ruff does not flag, and follow-up ideas outside the ticket's scope.
