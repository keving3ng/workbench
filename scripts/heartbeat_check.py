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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workbench.claim_cache import write_private

DESCRIPTION = (
    'Check Workbench heartbeats from outside the server and alert Kevin through Telegram and a push channel '
    'outside Telegram when a scheduled run is missed or Workbench does not answer. Run it every few minutes '
    'from launchd on the Mac.'
)
TIMEOUT_SECONDS = 20
EXIT_PROBLEMS = 2
EXIT_SEND_FAILED = 1
WORKBENCH_PROBLEM = 'workbench'
TELEGRAM = 'telegram'
PUSH = 'push'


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


def load_state(path: Path) -> dict[str, set[str]]:
    try:
        saved = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if 'open' in saved:
        return {TELEGRAM: set(saved['open'])}
    return {channel: set(names) for channel, names in saved.items()}


def save_state(path: Path, state: dict[str, set[str]]) -> None:
    write_private(path, {channel: sorted(names) for channel, names in state.items()})


def send_telegram(args: argparse.Namespace, text: str) -> None:
    body = urllib.parse.urlencode({'chat_id': args.chat_id, 'text': text}).encode()
    url = f'{args.telegram_api.rstrip("/")}/bot{read_secret(args.telegram_token_file)}/sendMessage'
    with urllib.request.urlopen(urllib.request.Request(url, data=body), timeout=TIMEOUT_SECONDS) as response:
        reply = json.load(response)
    if not reply.get('ok'):
        raise ValueError('Telegram did not accept the message')


def send_push(args: argparse.Namespace, text: str) -> None:
    request = urllib.request.Request(
        read_secret(args.push_url_file), data=text.encode(),
        headers={'Title': 'Workbench heartbeat', 'Priority': 'high', 'Content-Type': 'text/plain; charset=utf-8'},
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS):
        return


def channels(args: argparse.Namespace) -> dict:
    found = {}
    if args.chat_id:
        found[TELEGRAM] = send_telegram
    if args.push_url_file:
        found[PUSH] = send_push
    return found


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
    result.add_argument('--push-url-file', default=os.environ.get('WORKBENCH_ALERT_PUSH_URL_FILE', ''))
    result.add_argument('--state-file', default=str(home / '.local/state/workbench/heartbeat-check.json'))
    result.add_argument('--grace-seconds', type=float, default=300.0)
    result.add_argument('--telegram-api', default=os.environ.get('WORKBENCH_TELEGRAM_API', 'https://api.telegram.org'))
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    senders = channels(args)
    if not args.url or not senders:
        parser().error('--url (or WORKBENCH_URL) and --chat-id or --push-url-file are required')
    state_path = Path(args.state_file).expanduser()
    problems = find_problems(args)
    state = load_state(state_path)
    failed = []
    for channel, send in senders.items():
        text = message(problems, state.get(channel, set()))
        if text is None:
            continue
        try:
            send(args, text)
        except (urllib.error.URLError, OSError, ValueError) as error:
            print(f'heartbeat-check: {channel} send failed ({type(error).__name__}); will retry next run', flush=True)
            failed.append(channel)
            continue
        state[channel] = set(problems)
    save_state(state_path, state)
    print(f'heartbeat-check: {len(problems)} problem(s): ' + (', '.join(sorted(problems)) or 'none'), flush=True)
    if failed:
        return EXIT_SEND_FAILED
    return EXIT_PROBLEMS if problems else 0


if __name__ == '__main__':
    sys.exit(main())
