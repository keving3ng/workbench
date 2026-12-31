# Schedule time zones, heartbeats and the outside alert (BENCH-172, BENCH-180)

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
`next_due_at`, `late` and `skipped`. An entry is late when its next run is more than `grace_seconds` (default 300) overdue.
`late` at the top level lists the late names. Paused schedules are left out.

`skipped` is true when the schedule's last beat was a run Workbench skipped because the project is paused or
archived (BENCH-429). No ticket was created: `beat_at` is then the time of the skip, not of a run, and the entry is
not late. It turns false at the next real run, scheduled or manual. It is always false for job heartbeats and for
schedules that have not beaten yet.

Reading needs a signed-in session, an ordinary agent token, or a token minted with only the `heartbeat_check`
capability. That capability can read heartbeats and nothing else.

## Outside alert from the Mac

`scripts/heartbeat_check.py` runs on Kevin's Mac, outside Workbench and its host. It reads
`/api/heartbeats` and alerts when a run is late or Workbench does not answer at all (killed process, host
down, network). It has two channels, and each works on its own:

- Telegram: a message straight to the Bot API (`--chat-id`).
- Push, outside Telegram (BENCH-180): a plain-text `POST` to the URL saved in `--push-url-file`, with
  `Title` and `Priority: high` headers. This fits an [ntfy](https://ntfy.sh) topic
  (`https://ntfy.sh/<long random topic>`) and other services that take a plain-text webhook. Because Asks are
  posted to Telegram, a broken bot or a Telegram outage cannot hide a missed Ask window: the push still goes out.

Each channel messages once when a problem appears and once when everything is back, and the state file keeps
what each channel has been told. A channel that cannot be reached is retried on the next run (exit 1) without
repeating the alert on the channel that worked.

## The Ask window

The Ask window, when open Asks are posted and reviewed, is an ordinary Workbench schedule, for
example `{"kind": "daily", "time": "09:00", "timezone": "America/Toronto"}`. Each run writes the heartbeat
`schedule:<ID>`; a window that passes without a run (Workbench down, the ticker stopped) shows as late and the
checker alerts through both channels. If the job that posts the Asks runs outside Workbench, it also reports
`POST /api/heartbeats {"name": "ask-window", "every_seconds": 86400}` after each window so a stopped poster is
caught too.

Setup (Kevin):

1. Mint a read-only token while signed in: `POST /api/auth/tokens`
   `{"agent": "heartbeat-check", "capabilities": ["heartbeat_check"]}` (see `docs/agents.md`, Authentication),
   and save it to `~/.config/workbench/tokens/heartbeat-check` (mode 0600).
2. Save the Telegram bot token to `~/.config/workbench/telegram-bot-token` (mode 0600).
3. Install the ntfy app on the phone, subscribe to a long random topic, and save its URL to
   `~/.config/workbench/alert-push-url` (mode 0600; the topic name is the secret).
4. Run it every five minutes from launchd (`StartInterval` 300) with
   `python3 scripts/heartbeat_check.py --url https://<workbench host> --chat-id <chat id>
   --push-url-file ~/.config/workbench/alert-push-url`.
   `WORKBENCH_URL`, `WORKBENCH_ALERT_CHAT_ID` and `WORKBENCH_ALERT_PUSH_URL_FILE` can replace the flags.

With a five-minute check and a five-minute grace, a stopped digest job is reported within about ten minutes
of the window it missed. Exit codes: 0 all on time, 2 problems found, 1 a channel could not be reached.
