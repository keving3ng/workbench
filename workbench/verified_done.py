import json
import re
import sqlite3
import unicodedata

from workbench.blockers import COMMIT_PATTERN
from workbench.commits import same_commit
from workbench.sent_back import SENT_BACK_PROBLEM, still_sent_back

AUTO_DONE_WORK_TYPES = ('planned', 'experimental')
HUMAN_ONLY_LABELS = frozenset(
    {'human-step', 'human-only', 'human-signoff', 'human', 'security', 'security-core', 'design-choice', 'decision'}
)
SECURITY_LABELS = frozenset({'security', 'security-core'})
FIX_LABELS = frozenset({'bug', 'fix'})
INVISIBLE_CATEGORY = 'Cf'
LABEL_UNICODE_FORM = 'NFKC'
LABEL_JOINERS = re.compile(r'[\s_\u2010-\u2015\u2212-]+')
LABEL_JOINED_WITH = '-'
HOLD_LABELS = frozenset({'hold', 'on-hold'})
HELD_LABEL_PREFIX = 'needs-kevin'
SECURITY_MARK = 'security'


def label_key(label: str) -> str:
    text = unicodedata.normalize(LABEL_UNICODE_FORM, label)
    visible = ''.join(ch for ch in text if unicodedata.category(ch) != INVISIBLE_CATEGORY)
    return LABEL_JOINERS.sub(LABEL_JOINED_WITH, visible.strip().casefold())


def label_keys(labels: list[str]) -> set[str]:
    return {label_key(label) for label in labels}


def security_marked(labels: list[str]) -> set[str]:
    return {key for key in label_keys(labels) if SECURITY_MARK in key}


def human_hold_labels(task: dict) -> list[str]:
    held = {key for key in label_keys(task['labels'])
            if key in HUMAN_ONLY_LABELS or key in HOLD_LABELS or key.startswith(HELD_LABEL_PREFIX)}
    return sorted(held | security_marked(task['labels']))


def security_labels(task: dict) -> list[str]:
    return sorted(label_keys(task['labels']) & SECURITY_LABELS)


PROOF_HEADER = '## Proof'
PROOF_LINE_NAMES = ('change', 'slop', 'tests', 'red/green', 'ui', 'live', 'not verified')
NOT_APPLICABLE = 'n/a:'
UNFINISHED_DOCUMENT_STATES = ('draft', 'in_review', 'changes_requested')
DEFAULT_BRANCH_NAMES = ('main', 'master')
AUTO_DONE_NOTE = 'auto-done: verified'
CHANGE_LINE = re.compile(
    r'^(?P<sha>\S+) on (?P<branch>[^,]+), (?P<pushed>pushed to [^\s,]+|NOT pushed)(?P<dirty>, plus uncommitted '
    r'changes)?'
)
EXIT_CODE = re.compile(r'\bexit (\d+)\b')


PROOF_FORMAT = (
    'Proof format: end the result with a `## Proof` line, then one line each for change, slop, tests, red/green, ui, '
    'live and not verified. '
    'change: `<sha> on main, pushed to origin/main`. slop: `check PASS` plus details. tests: the backticked command '
    'and its exit code, '
    'for example `npm test` exit 0. red/green, ui, live and not verified: real evidence, or `n/a: <reason>`.'
)


PROOF_LINE_HELP = {
    'change': 'the commit, branch and where it is pushed: `<sha> on main, pushed to origin/main`',
    'slop': '`check PASS` plus details, or `n/a: <reason>`',
    'tests': 'the backticked test command and its exit code, for example `npm test` exit 0',
    'red/green': 'the test that failed before and passed after, or `n/a: <reason>`',
    'ui': 'what you saw in a browser, or `n/a: <reason>`',
    'live': 'the release and its health, or `n/a: <reason>`',
    'not verified': 'what you did not check, or `n/a: nothing outstanding`',
}
PROOF_EXAMPLE = (
    'What changed and why.\n\n'
    '## Proof\n'
    'change: <sha> on main, pushed to origin/main\n'
    'slop: check PASS, <details>\n'
    'tests: `<command>` exit 0\n'
    'red/green: <the test that failed before and passes now>\n'
    'ui: n/a: <reason>\n'
    'live: <release id and its health>\n'
    'not verified: <what you did not check, or n/a: nothing outstanding>'
)
PROOF_COMMAND_HINT = 'Run `slop.py proof` and paste its output into the result.'
PROOF_EXEMPT_WORK_TYPES = ('research', 'proposal')


def proof_block_problems(result: str | None) -> list[str]:
    values = proof_lines(result)
    if values is None:
        return ['the result has no `## Proof` block. ' + PROOF_COMMAND_HINT]
    problems = []
    for name in PROOF_LINE_NAMES:
        if not values[name]:
            problems.append(f'missing the line `{name}:`, which must give {PROOF_LINE_HELP[name]}')
        elif any(value in ('', 'n/a', NOT_APPLICABLE) for value in values[name]):
            problems.append(f'the line `{name}:` is empty; give {PROOF_LINE_HELP[name]}')
    return problems


def proof_lines(result: str | None) -> dict[str, list[str]] | None:
    lines = (result or '').splitlines()
    if PROOF_HEADER not in lines:
        return None
    block = lines[lines.index(PROOF_HEADER) + 1:]
    values = {name: [] for name in PROOF_LINE_NAMES}
    for raw in block:
        line = raw.strip().removeprefix('- ')
        for name in PROOF_LINE_NAMES:
            if line.startswith(name + ':'):
                values[name].append(line[len(name) + 1:].strip())
    return values


def applies(values: dict[str, list[str]]) -> bool:
    return any(not value.startswith(NOT_APPLICABLE) for value in values)


def shape_problems(values: dict[str, list[str]]) -> list[str]:
    problems = []
    for name in PROOF_LINE_NAMES:
        if not values[name]:
            problems.append(f'Proof is missing the line `{name}:`')
        elif any(value in ('', 'n/a', NOT_APPLICABLE) for value in values[name]):
            problems.append(f'Proof line `{name}:` is empty; write what was checked, or `n/a: <reason>`')
    return problems


def check_problems(values: dict[str, list[str]], labels: set[str]) -> list[str]:
    problems = []
    tests = values['tests']
    if not applies(tests):
        problems.append('Proof line `tests:` may not be n/a; name the test commands and their results')
    for value in tests:
        if value.startswith(NOT_APPLICABLE):
            continue
        codes = EXIT_CODE.findall(value)
        if '`' not in value or not codes:
            problems.append(f'Proof test line must name the command in backticks and its exit code: {value[:80]}')
        elif any(code != '0' for code in codes):
            problems.append(f'Proof shows a failing test command: {value[:80]}')
    if applies(values['slop']) and any(
        'check PASS' not in value for value in values['slop'] if not value.startswith(NOT_APPLICABLE)
    ):
        problems.append('Proof line `slop:` does not say `check PASS`')
    problems += lint_substitute_problems(values['slop'])
    red_green = values['red/green']
    if any(value.startswith('NOT PROVEN') for value in red_green):
        problems.append('Proof line `red/green:` says NOT PROVEN')
    if labels & FIX_LABELS and not applies(red_green):
        problems.append('A fix needs a Proof `red/green:` line showing the test fails before and passes after')
    return problems


def lint_substitute_problems(slop: list[str]) -> list[str]:
    problems = []
    for value in slop:
        if not value.startswith(NOT_APPLICABLE) or ('`' not in value and not EXIT_CODE.search(value)):
            continue
        codes = EXIT_CODE.findall(value)
        if '`' not in value or not codes:
            problems.append(f'Proof slop line must name the lint command in backticks and its exit code: {value[:80]}')
        elif any(code != '0' for code in codes):
            problems.append(f'Proof slop line shows a failing lint command: {value[:80]}')
    return problems


def change_problems(values: dict[str, list[str]], delivered_default_branch: bool) -> list[str]:
    change = values['change']
    if not applies(change):
        return ['Proof line `change:` may not be n/a; name the commit, branch and where it is pushed']
    match = CHANGE_LINE.match(change[0])
    if not match:
        return [
            'Proof line `change:` must read `<sha> on <branch>, pushed to <remote>/<branch>` (the slop.py proof format)'
        ]
    problems = []
    if match['pushed'] == 'NOT pushed':
        problems.append('Proof says the change is NOT pushed; push and merge it to the default branch first')
    if match['dirty']:
        problems.append('Proof says there were uncommitted changes; commit them and regenerate the Proof')
    on_default = match['branch'].strip() in DEFAULT_BRANCH_NAMES
    if not on_default and not delivered_default_branch:
        problems.append(
            f"Proof names branch '{match['branch']}', not the default branch ({' or '.join(DEFAULT_BRANCH_NAMES)}); "
            'merge it, then regenerate the Proof at the commit that was delivered from the default branch'
        )
    return problems


def delivery_receipts(db: sqlite3.Connection, task_id: str) -> list[dict]:
    return [
        json.loads(row['body'])
        for row in db.execute(
            "SELECT body FROM events WHERE task_id=? AND kind='task_delivered' ORDER BY id", (task_id,)
        )
    ]


def proof_commit(values: dict[str, list[str]]) -> str:
    match = CHANGE_LINE.match(values['change'][0]) if applies(values['change']) else None
    return match['sha'] if match else ''


def names_another_commit(receipt: dict, commit: str) -> bool:
    named = str(receipt.get('commit_sha'))
    return COMMIT_PATTERN.match(named) is not None and not same_commit(named, commit)


def delivered_healthy(receipts: list[dict], commit: str) -> bool:
    if not COMMIT_PATTERN.match(commit):
        return False
    judged = [r for r in receipts if not names_another_commit(r, commit)]
    if not judged or not COMMIT_PATTERN.match(str(judged[-1].get('commit_sha'))):
        return False
    return judged[-1].get('health_status') == 'healthy' and bool(judged[-1].get('default_branch'))


def runtime_problems(values: dict[str, list[str]], receipts: list[dict]) -> list[str]:
    if receipts and not applies(values['live']):
        return ['With a delivery recorded, Proof line `live:` may not be n/a; give the release and its health']
    if not (applies(values['live']) or receipts):
        return []
    if not delivered_healthy(receipts, proof_commit(values)):
        return [
            'A runtime change needs its newest delivery record (record_delivery) for the commit on the Proof '
            '`change:` line to have health_status healthy from the default branch; record that delivery, or '
            'regenerate the Proof at the delivered commit'
        ]
    return []


def guard_problems(db: sqlite3.Connection, task: dict) -> list[str]:
    problems = [SENT_BACK_PROBLEM] if still_sent_back(db, task['id']) else []
    if task['work_type'] not in AUTO_DONE_WORK_TYPES:
        problems.append(f"work_type {task['work_type']} always goes to human review")
    held = human_hold_labels(task)
    if held:
        problems.append(f"label {', '.join(held)} keeps this ticket with a human")
    states = ','.join('?' * len(UNFINISHED_DOCUMENT_STATES))
    if db.execute(f"SELECT 1 FROM documents WHERE task_id=? AND status IN ({states})",
                  (task['id'], *UNFINISHED_DOCUMENT_STATES)).fetchone():
        problems.append('an attached document is still waiting on review')
    if db.execute(
        "SELECT 1 FROM tasks WHERE parent_id=? AND status NOT IN ('done','cancelled')", (task['id'],)
    ).fetchone():
        problems.append('open subtickets remain')
    if task['blocked_by']:
        problems.append('unfinished dependencies remain')
    return problems


def verification_problems(db: sqlite3.Connection, task: dict) -> list[str]:
    problems = guard_problems(db, task)
    values = proof_lines(task['result'])
    if values is None:
        return [
            *problems,
            'the result has no `## Proof` block (run `slop.py proof` and paste its output into the result)',
        ]
    problems += shape_problems(values)
    if problems:
        return problems
    labels = label_keys(task['labels'])
    receipts = delivery_receipts(db, task['id'])
    delivered_default = delivered_healthy(receipts, proof_commit(values))
    return (
        problems
        + check_problems(values, labels)
        + change_problems(values, delivered_default)
        + runtime_problems(values, receipts)
    )
