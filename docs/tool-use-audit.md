# Weekly Workbench tool-use audit (BENCH-196)

A weekly Workbench schedule opens a Ready ticket in the `workbench` project. The agent that works it re-counts how
agents used the Workbench MCP since the last run, compares the counts with that run, and files tickets only for
patterns no open ticket covers. The first, manual pass (2026-12-18) filed BENCH-189 to BENCH-195.

Workbench itself runs nothing here: transcripts live on the agent's machine, so the agent runs
`scripts/tool_use_audit.py` there. The script only reads transcripts and writes its own state file.

## The schedule

Create it once with the MCP `create_schedule` tool (the idempotency key makes a second call return the same
schedule):

```json
{
  "project_id": "workbench",
  "idempotency_key": "bench-196-tool-use-audit",
  "title": "Weekly Workbench tool-use audit",
  "work_type": "research",
  "priority": 2,
  "labels": ["audit", "mcp"],
  "recurrence": {"kind": "cron", "cron": "0 9 * * 1", "timezone": "America/Toronto"},
  "description": "Follow docs/tool-use-audit.md: run scripts/tool_use_audit.py on the machine with the Claude Code transcripts, post its report as a comment on this ticket, search open tickets for each new finding and file tickets only for uncovered ones. Read-only on transcripts; do not change existing tickets; do not deploy.",
  "acceptance": "The report comment shows this run's counts next to the last run's. Every new finding is either linked to an open ticket that covers it or has a new ticket."
}
```

Every run also writes the `schedule:<ID>` heartbeat, so a missed week shows as late on `GET /api/heartbeats`.

## Each run

1. Run the audit. The state file holds the last run's counts; its end time is the next run's start.

   ```sh
   python3 scripts/tool_use_audit.py --state ~/.local/state/workbench/tool-use-audit.json
   ```

   The first run on a machine has no state file: pass `--since 2026-12-18T00:00:00Z` (the manual pass). If the
   state file is lost, take `since`/`until` and `counts` from the JSON block in the last run's comment, write
   them to the state file, and run again.

2. Post the whole Markdown output as a `comment` on the run's ticket. The table shows each count this run and last
   run, plus rates per 1000 calls so weeks of different length compare. The JSON block at the end is the record
   the next run can recover from.

3. For each line under "New findings" (findings the last run did not see), `search_content` open tickets in the
   `workbench` project for the tool name and the error text. If an open ticket covers it, name that ticket in the
   comment. Otherwise file one with `create_task` and put the finding key (for example
   `error: create_task: Project N not found`) in its description so later runs find it. Also check BENCH-13,
   BENCH-133 and BENCH-138 before filing schema-drift or efficiency findings.

4. Never edit, close or re-prioritise existing tickets, and deploy nothing. Complete the run ticket with the
   report comment as its result.

## What is counted

| Count | Meaning |
| --- | --- |
| `transcripts` | Transcript files with any entry in the window |
| `sessions` | Transcripts with at least one Workbench MCP call |
| `calls` | Calls to `mcp__workbench__*` tools (`--server` changes the name) |
| `errors` | Results with `is_error`; grouped by tool and first line, with ids and numbers replaced by `N` |
| `retries` | A call to the same tool straight after that tool failed |
| `oversized` | Results over `--oversize` characters (default 10000, the BENCH-192 target) |
| `workarounds` | Bash commands that reach Workbench around the MCP: `curl` to the API, `scripts/wb.py`, `sqlite3` on the database |

Long token-like strings in error lines are replaced by `…` before they are printed.
