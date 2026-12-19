#!/usr/bin/env python3
import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

DESCRIPTION = (
    'Check Workbench heartbeats from outside the server and message Telegram directly when a scheduled run '
    'is missed or Workbench does not answer. Run it every few minutes from launchd on the Mac.'
)
TIMEOUT_SECONDS = 20
EXIT_PROBLEMS = 2
EXIT_SEND_FAILED = 1
WORKBENCH_PROBLEM = 'workbench'


def read_secret(path: str) -> str:
    return Path(path).expanduser().read_text(encoding='utf-8').strip()


def when(timestamp: float | None) -> str:
    if timestamp is None:
        return 'never'
    return datetime.fromtimestamp(timestamp).astimezone().strftime('%a %d %b %H:%M %Z')


def fetch_report(args: argparse.Namespace) -> dict:
    query = urllib.parse.urlencode({'grace_seconds': args.grace_seconds})
    request = urllib.request.Request(
        args.url.rstrip('/') + '/api/heartbeats?' + query,
        headers={'Authorization': 'Bearer ' + read_secret(args.token_file), 'Accept': 'application/json'},
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return json.load(response)


def find_problems(args: argparse.Namespace) -> dict[str, str]:
    try:
        report = fetch_report(args)
    except urllib.error.HTTPError as error:
        return {WORKBENCH_PROBLEM: f'Workbench refused the heartbeat check (HTTP {error.code})'}
    except (urllib.error.URLError, OSError, ValueError) as error:
        reason = getattr(error, 'reason', None) or type(error).__name__
        return {WORKBENCH_PROBLEM: f'Workbench did not answer the heartbeat check ({reason})'}
    return {
        item['name']: (
            f"{item['detail'] or item['name']}: run due {when(item['next_due_at'])} did not happen "
            f"(last heartbeat {when(item['beat_at'])})"
        )
        for item in report.get('items', [])
        if item.get('late')
    }


def load_state(path: Path) -> set[str]:
    try:
        return set(json.loads(path.read_text(encoding='utf-8')).get('open', []))
    except (OSError, ValueError):
        return set()


def save_state(path: Path, names: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'open': sorted(names)}), encoding='utf-8')


def send_telegram(args: argparse.Namespace, text: str) -> None:
    body = urllib.parse.urlencode({'chat_id': args.chat_id, 'text': text}).encode()
    url = f'{args.telegram_api.rstrip("/")}/bot{read_secret(args.telegram_token_file)}/sendMessage'
    with urllib.request.urlopen(urllib.request.Request(url, data=body), timeout=TIMEOUT_SECONDS) as response:
        reply = json.load(response)
    if not reply.get('ok'):
        raise ValueError('Telegram did not accept the message')


def message(problems: dict[str, str], previous: set[str]) -> str | None:
    if set(problems) - previous:
        return 'Workbench heartbeat alert\n' + '\n'.join(f'- {problems[name]}' for name in sorted(problems))
    cleared = previous - set(problems)
    if cleared:
        return 'Workbench heartbeat recovered: ' + ', '.join(sorted(cleared))
    return None


def parser() -> argparse.ArgumentParser:
    home = Path('~')
    result = argparse.ArgumentParser(description=DESCRIPTION)
    result.add_argument('--url', default=os.environ.get('WORKBENCH_URL', ''))
    result.add_argument('--token-file', default=str(home / '.config/workbench/tokens/heartbeat-check'))
    result.add_argument('--telegram-token-file', default=str(home / '.config/workbench/telegram-bot-token'))
    result.add_argument('--chat-id', default=os.environ.get('WORKBENCH_ALERT_CHAT_ID', ''))
    result.add_argument('--state-file', default=str(home / '.local/state/workbench/heartbeat-check.json'))
    result.add_argument('--grace-seconds', type=float, default=300.0)
    result.add_argument('--telegram-api', default=os.environ.get('WORKBENCH_TELEGRAM_API', 'https://api.telegram.org'))
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if not args.url or not args.chat_id:
        parser().error('--url (or WORKBENCH_URL) and --chat-id (or WORKBENCH_ALERT_CHAT_ID) are required')
    state_path = Path(args.state_file).expanduser()
    problems = find_problems(args)
    previous = load_state(state_path)
    text = message(problems, previous)
    if text is not None:
        try:
            send_telegram(args, text)
        except (urllib.error.URLError, OSError, ValueError) as error:
            print(f'heartbeat-check: Telegram send failed ({type(error).__name__}); will retry next run', flush=True)
            return EXIT_SEND_FAILED
        save_state(state_path, set(problems))
    print(f'heartbeat-check: {len(problems)} problem(s): ' + (', '.join(sorted(problems)) or 'none'), flush=True)
    return EXIT_PROBLEMS if problems else 0


if __name__ == '__main__':
    sys.exit(main())
