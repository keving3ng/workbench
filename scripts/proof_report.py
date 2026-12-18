#!/usr/bin/env python3
import argparse
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workbench import client
from workbench.dashboard import agent_family
from workbench.verified_done import NOT_APPLICABLE, PROOF_EXEMPT_WORK_TYPES, PROOF_LINE_NAMES, proof_lines

DAY_SECONDS = 86400
PAGE_SIZE = 500
TOP_REASONS = 5
LEAVE_SHARE = 0.2
REJECT_SHARE = 0.5
EXPECTED_NA = frozenset({'not verified'})
REJECTABLE = frozenset({'red/green', 'slop'})
TICKET_ID = re.compile(r'\b[A-Z][A-Z0-9]*-\d+\b')
SHA = re.compile(r'\b[0-9a-f]{7,40}\b')
NUMBER = re.compile(r'\d+')
CLAUSE_END = re.compile(r'[;.(:—]| - ')
REASON_WIDTH = 60
LISTED_IDS = 20


def reason_group(value: str) -> str:
    text = value.removeprefix(NOT_APPLICABLE).strip().replace('`', '')
    text = NUMBER.sub('N', SHA.sub('', TICKET_ID.sub('', text)))
    text = CLAUSE_END.split(text, maxsplit=1)[0]
    return ' '.join(text.lower().split())[:REASON_WIDTH] or '(no reason)'


def finished_since(tasks: list[dict], since: float) -> list[dict]:
    return [t for t in tasks if t.get('status') == 'done' and (t.get('completed_at') or 0) >= since]


def fetch_done(since: float) -> list[dict]:
    tasks, offset = [], 0
    while offset is not None:
        page = client.request(
            'GET', f'/api/tasks?status=done&sort_by=completed&sort_direction=desc&limit={PAGE_SIZE}&offset={offset}'
        )
        tasks += page['items']
        if any((t.get('completed_at') or 0) < since for t in page['items']):
            break
        offset = page['next_offset']
    return finished_since(tasks, since)


def tally(tasks: list[dict]) -> dict:
    lines = {name: {
        'real': 0, 'na': 0, 'project': defaultdict(Counter), 'finisher': defaultdict(Counter),
        'reasons': defaultdict(list), 'held': 0, 'held_na': 0,
    } for name in PROOF_LINE_NAMES}
    without_proof = []
    for task in sorted(tasks, key=lambda t: t['id']):
        values = proof_lines(task.get('result'))
        if values is None:
            without_proof.append(task['id'])
            continue
        held = task.get('work_type') not in PROOF_EXEMPT_WORK_TYPES
        finisher = agent_family(task.get('updated_by') or '')
        for name in PROOF_LINE_NAMES:
            if not values[name]:
                continue
            line = lines[name]
            skipped = [v for v in values[name] if v.startswith(NOT_APPLICABLE)]
            kind = 'na' if len(skipped) == len(values[name]) else 'real'
            line[kind] += 1
            line['project'][task.get('project_id') or '?'][kind] += 1
            line['finisher'][finisher][kind] += 1
            line['held'] += held
            line['held_na'] += held and kind == 'na'
            for value in skipped[:1] if kind == 'na' else []:
                line['reasons'][reason_group(value)].append(task['id'])
    return {'lines': lines, 'without_proof': without_proof, 'count': len(tasks)}


def recommend(name: str, line: dict) -> tuple[str, int, str]:
    if not line['na']:
        return 'leave it', 0, 'never skipped'
    if name in EXPECTED_NA:
        return 'leave it', 0, '`n/a: nothing outstanding` is the answer the guide asks for'
    share = line['held_na'] / line['held'] if line['held'] else 0
    reason, ids = max(line['reasons'].items(), key=lambda item: (len(item[1]), item[0]))
    if share <= LEAVE_SHARE:
        return 'leave it', line['held_na'], f'skipped on {share:.0%} of planned/experimental tickets'
    if len(ids) >= REJECT_SHARE * line['na']:
        if name in REJECTABLE:
            return f'reject the reason "{reason}"', len(ids), f'{len(ids)} of {line["na"]} skips give it'
        return 'reword the guide', len(ids), f'name "{reason}" as the accepted n/a ({len(ids)} of {line["na"]} skips)'
    return 'reword the guide', line['held_na'], f'skipped on {share:.0%} of planned/experimental tickets, reasons vary'


def table(title: str, groups: dict) -> list[str]:
    rows = [f'| {title} | real | n/a | n/a share |', '|---|---:|---:|---:|']
    for key, counts in sorted(groups.items(), key=lambda item: (-sum(item[1].values()), item[0])):
        total = counts['real'] + counts['na']
        share = f"{counts['na'] / total:.0%}" if total else '-'
        rows.append(f"| {key} | {counts['real']} | {counts['na']} | {share} |")
    return rows


def render(data: dict, days: int, now: float) -> str:
    lines = data['lines']
    day = time.strftime('%Y-%m-%d', time.gmtime(now))
    out = [
        f'# Proof lines skipped with n/a: last {days} days to {day}', '',
        f"{data['count']} tickets finished; {len(data['without_proof'])} without a `## Proof` block "
        f"({', '.join(data['without_proof'][:LISTED_IDS]) or 'none'}"
        f"{' ...' if len(data['without_proof']) > LISTED_IDS else ''}).",
        'A line counts as n/a when every value it gives starts with `n/a:`. Finisher is the agent family of the '
        "ticket's last updater.", '', '## Per line', '',
    ]
    out += table('line', {name: {'real': lines[name]['real'], 'na': lines[name]['na']} for name in PROOF_LINE_NAMES})
    reasons = Counter()
    for name in PROOF_LINE_NAMES:
        for reason, ids in lines[name]['reasons'].items():
            reasons[(name, reason)] = len(ids)
    out += ['', f'## The {TOP_REASONS} most common reasons', '']
    out += ['| line | reason | tickets | ids |', '|---|---|---:|---|']
    for (name, reason), count in sorted(reasons.items(), key=lambda item: (-item[1], item[0]))[:TOP_REASONS]:
        out.append(f"| {name} | {reason} | {count} | {', '.join(lines[name]['reasons'][reason])} |")
    out += ['', '## Recommendations', '', '| line | advice | tickets affected | why |', '|---|---|---:|---|']
    for name in PROOF_LINE_NAMES:
        advice, affected, why = recommend(name, lines[name])
        out.append(f'| {name} | {advice} | {affected} | {why} |')
    for name in PROOF_LINE_NAMES:
        if lines[name]['real'] + lines[name]['na']:
            out += ['', f'## {name}', '', *table('project', lines[name]['project']), '',
                    *table('finisher', lines[name]['finisher'])]
    return '\n'.join(out) + '\n'


DESCRIPTION = """BENCH-163: how often finished tickets skip their Proof lines with `n/a: <reason>`.

Read-only. Pages through GET /api/tasks?status=done over the Workbench API (WORKBENCH_URL and the agent token, as
scripts/wb.py), or reads a saved GET /api/export snapshot with --export. Never opens the live database file and never
writes. Prints a Markdown report: per Proof line, real evidence against n/a by project and by finisher, the five most
common n/a reasons with ticket ids, and one recommendation per line.

    python3 scripts/proof_report.py --days 30 > proof-report.md
    python3 scripts/proof_report.py --export workbench-export.json
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--days', type=int, default=30)
    parser.add_argument('--export', type=Path, help='a saved GET /api/export JSON file instead of the API')
    args = parser.parse_args()
    if os.getenv('WORKBENCH_DB'):
        parser.error('unset WORKBENCH_DB: this report reads the API, not the database file')
    now = time.time()
    since = now - args.days * DAY_SECONDS
    tasks = finished_since(json.loads(args.export.read_text())['tasks'], since) if args.export else fetch_done(since)
    sys.stdout.write(render(tally(tasks), args.days, now))
    return 0


if __name__ == '__main__':
    sys.exit(main())
