# Feature map

The web UI's views and where they live. Use these names in tickets and in `scripts/ui_smoke.mjs`.

| View | Route | What it shows |
| --- | --- | --- |
| Dashboard | `/` | Task counts and the task list across all projects |
| Project | `/?project=<id>` | One project: its context, status badge (Paused or Archived), and tasks |
| Task modal | `/?project=<id>#<TASK-ID>` | One task: blocker panel, description, acceptance, events, documents |
| Review queue | `/?view=reviews` | Tasks and documents waiting for a human decision, oldest first, with the review reason; a banner past 5 tasks in review; then "Waiting on other work", then recently auto-done |
| Your actions | `/?view=actions` | Blocked tickets waiting on your hands, with numbered `user_action` steps and a Done control that hands each back to its agent; the nav shows the count (`youractions.js`, `/api/your-actions`) |
| Documents and reviews | `/?view=documents` | Every document and its revisions |
| Memories | `/?view=memories` | Project memory documents |
| Milestones | `/?view=milestones` | Milestones and initiatives with progress |
| Roadmap | `/roadmap` | Open milestones due this week, this month and later, with done when, open tickets and forecast (`roadmap.js`, `/api/roadmap`) |
| Schedules | `/?view=schedules` | Recurring task schedules |
| Tool-use audit | `scripts/tool_use_audit.py` | Weekly count of Workbench MCP errors, retries and workarounds; see [tool-use-audit.md](tool-use-audit.md) |
| Artifacts | `/?view=artifacts` | Saved files |
| Audit log | `/?view=audit` | Dispatch, claim, review and delivery events; `&audit_type=` filters |
| Stats | `/?view=stats` | Workspace statistics; `?project=<id>` narrows to one project |

Client code: `workbench/static/app.js` wires the views; extracted render modules sit beside it
(`reviewcard.js`, `taskrow.js`, `audit.js`, `reviewdecision.js`, `refresh.js`). The API behind each
view is listed in `docs/agents.md`.
