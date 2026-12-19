# Schedule time zones, heartbeats and the outside alert (BENCH-172)

## Time zones

Daily and cron schedules take an IANA `timezone` in their recurrence. Runs keep their wall-clock time when
daylight saving starts or ends, so an Ask window at 09:00 America/Toronto stays at 09:00 local all year
(14:00 UTC in winter, 13:00 UTC in summer).

```json
{"recurrence": {"kind": "daily", "time": "09:00", "timezone": "America/Toronto"}}
{"recurrence": {"kind": "cron", "cron": "30 8 * * 1-5", "timezone": "America/Toronto"}}
```

Without `timezone` a rule stays in UTC, as before. Existing schedules are not changed: set the zone on the
digest and Ask-window schedules with `update_schedule` (or `PATCH /api/schedules/{id}`), sending the whole
recurrence object.

## Heartbeats

Every schedule run (the ticker or a manual trigger) writes a heartbeat named `schedule:<ID>` in the same
transaction as the run. A job that runs outside Workbench (for example the Telegram digest sender) reports each
finished run itself:

```
POST /api/heartbeats {"name": "telegram-digest", "next_due_at": 1797000000, "detail": "digest sent"}
POST /api/heartbeats {"name": "telegram-digest", "every_seconds": 86400}
```

`GET /api/heartbeats?grace_seconds=300` lists every enabled schedule and every job heartbeat with `beat_at`,
`next_due_at` and `late`. An entry is late when its next run is more than `grace_seconds` (default 300) overdue.
`late` at the top level lists the late names. Paused schedules are left out.

Reading needs a signed-in session, an ordinary agent token, or a token minted with only the `heartbeat_check`
capability. That capability can read heartbeats and nothing else.

## Outside alert from the Mac

`scripts/heartbeat_check.py` runs on Kevin's Mac, outside Workbench and its host. It reads
`/api/heartbeats` and sends a Telegram message straight to the Bot API when a run is late or Workbench does
not answer at all (killed process, host down, network). It messages once when a problem appears and once
when everything is back, and keeps what it has reported in a small state file. If Telegram cannot be reached
it exits 1 and tries again on the next run.

Setup (Kevin):

1. Mint a read-only token while signed in: `POST /api/auth/tokens`
   `{"agent": "heartbeat-check", "capabilities": ["heartbeat_check"]}` (see `docs/agents.md`, Authentication),
   and save it to `~/.config/workbench/tokens/heartbeat-check` (mode 0600).
2. Save the Telegram bot token to `~/.config/workbench/telegram-bot-token` (mode 0600).
3. Run it every five minutes from launchd (`StartInterval` 300) with
   `python3 scripts/heartbeat_check.py --url https://<workbench host> --chat-id <chat id>`.
   `WORKBENCH_URL` and `WORKBENCH_ALERT_CHAT_ID` can replace the two flags.

With a five-minute check and a five-minute grace, a stopped digest job is reported within about ten minutes
of the window it missed. Exit codes: 0 all on time, 2 problems found, 1 Telegram send failed.
