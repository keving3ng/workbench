"""Manual, coordinator-triggered import of private GitHub idea issues."""
import json
import os
import re
import subprocess
from collections.abc import Callable, Iterable
from datetime import datetime, timezone
from typing import NamedTuple
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

BASE_ISSUE_EDIT_ARGS = 4

REPOSITORY = 'keving3ng/workbench-intake'
INTAKE_LABEL = 'intake'
CLARIFICATION_LABEL = 'needs-clarification'
WORK_TYPES = {'planned', 'experimental', 'research', 'proposal'}
MAX_ISSUE_NUMBER = 2**31 - 1

# request(method, path, body=None): the Workbench API call that process_intake receives from its caller.
Request = Callable[..., object]

# Screen for common credentials/identifiers without returning the matching text.
_SECRET_PATTERNS = (
    re.compile(r'-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----', re.I),
    re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b'),
    re.compile(r'\bxox[baprs]-[A-Za-z0-9-]{10,}\b'),
    re.compile(r'\bAKIA[0-9A-Z]{16}\b'),
    re.compile(
        r'\b(?:password|passwd|secret|api[_-]?key|access[_-]?token|client[_-]?secret)\s*[:=]\s*["\']?[^\s"\']{8,}', re.I
    ),
    re.compile(r'\b(?:bearer|token)\s+[A-Za-z0-9._~+/=-]{20,}', re.I),
    re.compile(r'\b\d{3}-\d{2}-\d{4}\b'),
)
_URL_PATTERN = re.compile(r'https?://[^\s<>()]+', re.I)
_SENSITIVE_QUERY_KEYS = {'token', 'access_token', 'api_key', 'key', 'password', 'secret', 'auth', 'authorization'}
_HTML_COMMENT = re.compile(r'<!--.*?-->', re.S)
_HEADING = re.compile(r'^##\s+(.+?)\s*$', re.M)
_RECEIPT_KEY = re.compile(r'^key:\s*(github:keving3ng/workbench-intake#\d+)\s*$', re.M | re.I)
_RECEIPT_TASK = re.compile(r'^workbench_ticket_id:\s*([A-Z][A-Z0-9_]*-\d+)\s*$', re.M | re.I)
_RECEIPT_URL = re.compile(r'^workbench_ticket_url:\s*(https://\S+)\s*$', re.M | re.I)
_RECEIPT_OUTCOME = re.compile(r'^filing_outcome:\s*(created|reused)\s*$', re.M | re.I)
_RECEIPT_TIME = re.compile(r'^filed_at:\s*(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)\s*$', re.M | re.I)


class IntakeError(RuntimeError):
    """A safe error string suitable for MCP output; never contains issue text."""


def has_secret(value: object) -> bool:
    """Return True for likely secrets; never return or log a matched snippet."""
    if not isinstance(value, str):
        return False
    if any(pattern.search(value) for pattern in _SECRET_PATTERNS):
        return True
    for match in _URL_PATTERN.finditer(value):
        raw = match.group(0).rstrip('.,;')
        try:
            parsed = urlsplit(raw)
            if parsed.username or parsed.password:
                return True
            if any(
                key.casefold() in _SENSITIVE_QUERY_KEYS and item
                for key, item in parse_qsl(parsed.query, keep_blank_values=True)
            ):
                return True
        except ValueError:
            # A malformed URL is still untrusted input, but not evidence of a secret.
            continue
    return False


def _section(body: str | None, wanted: set[str]) -> str:
    headings = list(_HEADING.finditer(body or ''))
    for index, heading in enumerate(headings):
        name = heading.group(1).strip().casefold()
        if name not in wanted:
            continue
        start = heading.end()
        end = headings[index + 1].start() if index + 1 < len(headings) else len(body)
        text = _HTML_COMMENT.sub('', body[start:end])
        # Keep the submitted text intact, removing only the template's separator lines.
        return text.strip('\r\n')
    return ''


def _clean_value(value: object) -> str:
    return value.strip() if isinstance(value, str) else ''


HINT_PRIORITY_FLOOR = 1  # a submitter hint never creates a P0
HINT_PRIORITY_CEILING = 3
DEFAULT_PRIORITY = 2


def priority_from_hint(hint: int | str | None) -> int:
    """Map an advisory priority_hint (0-3) to a ticket priority bounded to P1-P3."""
    if hint is None:
        return DEFAULT_PRIORITY
    return max(HINT_PRIORITY_FLOOR, min(HINT_PRIORITY_CEILING, int(hint)))


def work_type_for(hint: str | None, acceptance_criteria: str | None) -> str:
    """Use the submitter's work_type hint; with no hint and no acceptance criteria, file a proposal."""
    if hint:
        return hint
    return 'planned' if (acceptance_criteria or '').strip() else 'proposal'


def _hints(context: str | None) -> tuple[dict, list[str]]:
    values = {'work_type': [], 'priority_hint': []}
    for line in (context or '').splitlines():
        match = re.match(r'^\s*(?:[-*]\s*)?(work_type|priority_hint)\s*:\s*(.*?)\s*$', line, re.I)
        if match:
            key, value = match.group(1).casefold(), match.group(2).strip().strip('`')
            values[key].append(value)
    invalid = []
    parsed = {}
    for key, items in values.items():
        if not items:
            continue
        if len(items) != 1:
            invalid.append(key)
            continue
        value = items[0]
        invalid_work_type = key == 'work_type' and value not in WORK_TYPES
        invalid_priority = key == 'priority_hint' and value not in {'0', '1', '2', '3'}
        if invalid_work_type or invalid_priority:
            invalid.append(key)
        else:
            parsed[key] = value
    return parsed, invalid


def parse_issue(issue: dict) -> dict:
    """Extract template fields and classify validation without altering request text."""
    if not isinstance(issue, dict):
        raise IntakeError('GitHub returned an invalid issue record.')
    body = issue.get('body') or ''
    original = _section(body, {'original request'})
    acceptance = _section(body, {'acceptance criteria'})
    context = _section(body, {'context and supporting links'})
    hints, invalid_hints = _hints(context)
    comments = issue.get('comments') or []
    comment_bodies = [c.get('body', '') for c in comments if isinstance(c, dict) and isinstance(c.get('body', ''), str)]
    url = issue.get('url') or ''
    sensitive_text = [issue.get('title', ''), body, url, *comment_bodies]
    sensitive = any(has_secret(item) for item in sensitive_text)
    failures = []
    if not _clean_value(issue.get('title')):
        failures.append('title')
    if not _clean_value(original):
        failures.append('original_request')
    failures.extend(f'hint:{key}' for key in invalid_hints)
    return {
        'number': issue.get('number'),
        'title': _clean_value(issue.get('title')),
        'url': url,
        'state': issue.get('state', 'OPEN'),
        'labels': [label.get('name') if isinstance(label, dict) else label for label in (issue.get('labels') or [])],
        'original_request': original,
        'acceptance_criteria': acceptance,
        'context': context,
        'hints': hints,
        'clarifications': comment_bodies,
        'validation_failures': failures,
        'secret_detected': sensitive,
    }


class GitHubCLI:
    """Small allowlisted wrapper around the host's already-configured `gh` CLI."""
    def __init__(self, runner: Callable[..., subprocess.CompletedProcess] | None = None) -> None:
        self.runner = runner or subprocess.run

    def _run(self, args: list[str], json_output: bool = False) -> object:
        try:
            result = self.runner(['gh', *args], capture_output=True, text=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise IntakeError('GitHub CLI is unavailable or timed out; no issue change was confirmed.') from None
        if result.returncode:
            # stderr can echo user-controlled issue data; do not pass it through.
            raise IntakeError('GitHub operation failed; reconcile the issue state before retrying.')
        if not json_output:
            return None
        try:
            return json.loads(result.stdout)
        except (ValueError, TypeError):
            raise IntakeError('GitHub returned an unreadable response; no success was recorded.') from None

    def list_open(self) -> list:
        issues = self._run(['issue', 'list', '--repo', REPOSITORY, '--state', 'open', '--label', INTAKE_LABEL,
                            '--limit', '100', '--json', 'number,title,url,body,labels'], True)
        if not isinstance(issues, list):
            raise IntakeError('GitHub returned an invalid issue list.')
        return issues

    def get_issue(self, number: int) -> dict:
        issue = self._run(['issue', 'view', str(number), '--repo', REPOSITORY,
                           '--json', 'number,title,url,body,state,labels,comments'], True)
        if not isinstance(issue, dict):
            raise IntakeError('GitHub returned an invalid issue record.')
        return issue

    def add_comment(self, number: int, body: str) -> None:
        self._run(['issue', 'comment', str(number), '--repo', REPOSITORY, '--body', body])

    def edit_labels(self, number: int, add: Iterable[str] = (), remove: Iterable[str] = ()) -> None:
        args = ['issue', 'edit', str(number), '--repo', REPOSITORY]
        for label in add:
            args.extend(['--add-label', label])
        for label in remove:
            args.extend(['--remove-label', label])
        if len(args) > BASE_ISSUE_EDIT_ARGS:
            self._run(args)

    def close(self, number: int) -> None:
        self._run(['issue', 'close', str(number), '--repo', REPOSITORY, '--reason', 'completed'])


def _issue_number(value: object) -> int:
    if type(value) is not int or not (1 <= value <= MAX_ISSUE_NUMBER):
        raise IntakeError('issue_number must be a positive integer.')
    return value


def _labels(issue: dict) -> set[str]:
    return {str(label).casefold() for label in issue.get('labels', [])}


def _clarification_marker(number: int, field: str) -> str:
    return f'<!-- workbench-intake:clarification:{number}:{field} -->'


def _ask_for_clarification(github: GitHubCLI, issue: dict, field: str, question: str) -> dict:
    number = issue['number']
    marker = _clarification_marker(number, field)
    if not any(marker in body for body in issue.get('clarifications', [])):
        github.add_comment(number, question + '\n\n' + marker)
    # Keep the intake label so list_open still finds the issue once the submitter answers.
    github.edit_labels(number, add=[CLARIFICATION_LABEL])
    return {
        'status': 'needs_clarification',
        'issue_number': number,
        'field': field,
        'message': 'The issue remains open. A clarification request was recorded without creating a Workbench ticket.',
    }


def _project_context(request: Request, project_id: str) -> dict | None:
    projects = request('GET', '/api/projects')
    items = projects.get('items', []) if isinstance(projects, dict) else []
    project = next((item for item in items if item.get('id') == project_id), None)
    if not project:
        return None
    # Resolve the catalog's current project record before filing. Instructions are
    # informational and are never interpreted as commands from issue content.
    context = request('GET', '/api/projects/' + quote(project_id, safe='') + '/context?sections=project')
    return context.get('project') if isinstance(context, dict) else None


def _tasks(request: Request, project_id: str | None = None, q: str | None = None) -> list[dict]:
    items, offset, limit = [], 0, 500
    while True:
        params = {'limit': limit, 'offset': offset}
        if project_id:
            params['project_id'] = project_id
        if q:
            params['q'] = q
        response = request('GET', '/api/tasks?' + urlencode(params))
        page = response.get('items', []) if isinstance(response, dict) else []
        if not isinstance(page, list):
            raise IntakeError('Workbench returned an invalid task list.')
        items.extend(page)
        if len(page) < limit:
            return items
        offset += limit


def _normalized(text: str | None) -> str:
    return ' '.join(re.findall(r'[a-z0-9]+', (text or '').casefold()))


def _duplicates(request: Request, project_id: str, parsed: dict, key: str) -> tuple[list[dict], list[dict]]:
    # Intake keys are globally unique. Search across projects for a prior filing
    # before applying project-scoped semantic matching, so a misrouted earlier
    # attempt cannot be hidden by the selected project filter.
    all_tasks = _tasks(request)
    exact = [task for task in all_tasks if (task.get('source') or {}).get('intake_key') == key]
    if exact:
        return exact, []
    tasks = [task for task in all_tasks if task.get('project_id') == project_id]
    title = _normalized(parsed['title'])
    request_text = _normalized(parsed['original_request'])
    matches = []
    for task in tasks:
        task_title = _normalized(task.get('title'))
        description = _normalized(task.get('description'))
        same_title = bool(title and task_title == title)
        request_excerpt = request_text[:100]
        same_request = bool(request_excerpt and request_excerpt in description)
        if same_title or same_request:
            matches.append(task)
    return [], matches


def _workbench_base_url() -> str:
    base = os.getenv('WORKBENCH_URL', '').rstrip('/')
    if not base.startswith('https://'):
        raise IntakeError('Set WORKBENCH_URL to the https URL of the Workbench web UI; intake receipts link to it.')
    return base


def _task_url(task: dict) -> str:
    # The frontend opens a task with ?project=<id>#<task-id>; the base is the configured Workbench URL.
    query = urlencode({'project': task['project_id']})
    return f'{_workbench_base_url()}/?{query}#{quote(task["id"], safe="")}'


class _Filing(NamedTuple):
    """The Workbench ticket an intake issue is expected to map to."""
    project_id: str
    key: str
    issue_number: int
    issue_url: str


def _verify_task(request: Request, task_id: str, filing: _Filing, original: str) -> dict:
    task = request('GET', '/api/tasks/' + quote(task_id, safe=''))
    source = task.get('source') or {} if isinstance(task, dict) else {}
    if (not isinstance(task, dict) or task.get('id') != task_id or task.get('project_id') != filing.project_id
            or source.get('intake_key') != filing.key or source.get('issue_number') != filing.issue_number
            or source.get('repository') != REPOSITORY or source.get('issue_url') != filing.issue_url
            or original not in (task.get('description') or '')):
        raise IntakeError('Workbench write could not be verified; reconcile by intake key before retrying.')
    return task


def _verify_duplicate_provenance(request: Request, task_id: str, project_id: str, key: str, issue_url: str) -> dict:
    task = request('GET', '/api/tasks/' + quote(task_id, safe=''))
    marker = f'GitHub issue #{key.rsplit("#", 1)[1]} ({issue_url}); deduplication key `{key}`.'
    events = task.get('events', []) if isinstance(task, dict) else []
    if (not isinstance(task, dict) or task.get('id') != task_id or task.get('project_id') != project_id
            or not any(event.get('kind') == 'comment' and marker in (event.get('body') or '') for event in events)):
        raise IntakeError('Existing-ticket provenance could not be verified; reconcile before retrying.')
    return task


def _receipt_comment(task: dict, filing_outcome: str, key: str) -> str:
    filed_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
    return '\n'.join((
        'Workbench intake receipt',
        f'workbench_ticket_id: {task["id"]}',
        f'workbench_ticket_url: {_task_url(task)}',
        f'filing_outcome: {filing_outcome}',
        f'filed_at: {filed_at}',
        f'key: {key}',
    ))


def _read_receipt(issue: dict) -> tuple[str, dict | None]:
    receipts = []
    for comment in issue.get('clarifications', []):
        key = _RECEIPT_KEY.search(comment)
        task_id = _RECEIPT_TASK.search(comment)
        url = _RECEIPT_URL.search(comment)
        outcome = _RECEIPT_OUTCOME.search(comment)
        filed_at = _RECEIPT_TIME.search(comment)
        if key or task_id or url or outcome or filed_at:
            if not (key and task_id and url and outcome and filed_at):
                return 'invalid', None
            try:
                datetime.strptime(filed_at.group(1), '%Y-%m-%dT%H:%M:%SZ')
            except ValueError:
                return 'invalid', None
            receipts.append({'key': key.group(1), 'task_id': task_id.group(1).upper(), 'url': url.group(1),
                             'outcome': outcome.group(1).casefold(), 'filed_at': filed_at.group(1)})
    if not receipts:
        return 'missing', None
    if any(receipt != receipts[0] for receipt in receipts[1:]):
        return 'conflict', None
    return 'valid', receipts[0]


def _list_issues(github: GitHubCLI) -> dict:
    result = []
    for issue in github.list_open():
        parsed = parse_issue(issue)
        # Don't return any user-controlled strings when a secret is suspected.
        result.append(
            {
                'issue_number': parsed['number'],
                'url': parsed['url'],
                'title': '[withheld: sensitive content detected]' if parsed['secret_detected'] else parsed['title'],
                'labels': parsed['labels'],
                'secret_detected': parsed['secret_detected'],
            }
        )
    return {'status': 'ok', 'repository': REPOSITORY, 'issues': result}


def _is_open(issue: dict) -> bool:
    return str(issue.get('state', 'OPEN')).upper() == 'OPEN'


class _Issue(NamedTuple):
    number: int
    state: str
    labels: set
    parsed: dict


def _check_operation_allowed(operation: str, issue: _Issue, receipt_state: str) -> None:
    has_intake_label = bool({INTAKE_LABEL, CLARIFICATION_LABEL} & issue.labels)
    if operation == 'import' and issue.state == 'OPEN' and not has_intake_label and receipt_state == 'missing':
        raise IntakeError('Issue is not an open intake issue and has no prior receipt; no action was taken.')
    if operation == 'inspect' and not has_intake_label:
        raise IntakeError('Only labeled intake issues can be inspected.')


def _secret_detected_response(github: GitHubCLI, operation: str, issue: _Issue) -> dict:
    # Never echo, copy, comment on, or file suspected secret material.
    if operation == 'import' and (INTAKE_LABEL in issue.labels or CLARIFICATION_LABEL in issue.labels):
        github.edit_labels(issue.number, add=[CLARIFICATION_LABEL], remove=[INTAKE_LABEL])
    return {
        'status': 'secret_detected',
        'issue_number': issue.number,
        'message': 'No issue content was copied or echoed. The issue must be remediated privately before filing.',
    }


def _validation_question(field: str) -> str:
    if field.startswith('hint:'):
        if field.split(':', 1)[1] == 'work_type':
            return 'Could you correct the optional work_type hint to planned, experimental, research, or proposal?'
        return 'Could you correct the optional priority_hint to 0, 1, 2, or 3?'
    return {
        'title': 'Could you add a short descriptive title to this Idea issue?',
        'original_request': 'Could you add the nonempty Original request in the Idea issue template?',
    }[field]


def _refile_receipted_issue(request: Request, github: GitHubCLI, issue: _Issue, existing_receipt: dict) -> dict:
    number = issue.number
    if existing_receipt['key'] != f'github:{REPOSITORY}#{number}':
        raise IntakeError('Existing receipt has a different deduplication key; no issue was changed.')
    task = request('GET', '/api/tasks/' + quote(existing_receipt['task_id'], safe=''))
    source = task.get('source') or {} if isinstance(task, dict) else {}
    if (not isinstance(task, dict) or task.get('id') != existing_receipt['task_id']
            or source.get('intake_key') != existing_receipt['key']
            or source.get('issue_number') != number
            or source.get('repository') != REPOSITORY
            or source.get('issue_url') != issue.parsed['url']
            or _task_url(task) != existing_receipt['url']):
        raise IntakeError('Existing receipt could not be reconciled to the verified Workbench task.')
    # Keep the intake label on filed (closed) issues so they stay discoverable.
    github.edit_labels(number, remove=[CLARIFICATION_LABEL])
    if _is_open(github.get_issue(number)):
        github.close(number)
    if str(github.get_issue(number).get('state', 'OPEN')).upper() != 'CLOSED':
        raise IntakeError('The receipt is verified but issue closure was not confirmed.')
    return {'status': 'filed', 'issue_number': number, 'task_id': task['id'],
            'project_id': task['project_id'], 'filing_outcome': existing_receipt['outcome'],
            'key': existing_receipt['key'], 'workbench_ticket_url': existing_receipt['url'],
            'issue_state': 'CLOSED'}


def _require_project(request: Request, args: dict) -> str:
    project_id = args.get('project_id')
    if not isinstance(project_id, str) or not project_id.strip():
        # Choosing the project is the coordinator's job; never ask the submitter.
        raise IntakeError(
            'project_id is required for import: resolve the owning Workbench project yourself (projects tool) and pass '
            'it. Nothing was posted to GitHub.'
        )
    project_id = project_id.strip().lower()
    if not _project_context(request, project_id):
        raise IntakeError(
            f"Workbench project '{project_id}' was not found; pass an existing "
            "project id (projects tool). Nothing was posted to GitHub."
        )
    return project_id


class _Resolved(NamedTuple):
    task: dict
    filing_outcome: str
    duplicate_reuse: bool


def _task_description(parsed: dict, number: int, key: str) -> str:
    context = parsed['context'].strip()
    clarifications = [line.strip() for line in parsed['clarifications'] if line.strip()
                      and 'workbench-intake:clarification:' not in line
                      and not _RECEIPT_KEY.search(line)]
    sections = [f'Intake source: GitHub issue #{number} ({parsed["url"]})',
                f'Intake key: {key}', '', '## Original request (verbatim)', parsed['original_request']]
    if context:
        sections.extend(['', '## Context and supporting links (as submitted)', context])
    if clarifications:
        sections.extend(['', '## Clarifications (as submitted)', '\n\n'.join(clarifications)])
    return '\n'.join(sections)


def _create_task(request: Request, parsed: dict, project_id: str, key: str, number: int) -> dict:
    source = {'source': 'github', 'repository': REPOSITORY, 'issue_number': number,
              'issue_url': parsed['url'], 'intake_key': key,
              'advisory_hints': parsed['hints']}
    payload = {
        'project_id': project_id,
        'title': parsed['title'],
        'description': _task_description(parsed, number, key),
        'acceptance': parsed['acceptance_criteria'],
        'status': 'needs_spec',
        'priority': priority_from_hint(parsed['hints'].get('priority_hint')),
        'work_type': work_type_for(parsed['hints'].get('work_type'), parsed['acceptance_criteria']),
        'labels': ['intake', 'github'],
        'source': source,
        'idempotency_key': key,
    }
    return request('POST', '/api/tasks', payload)


def _reuse_duplicate(request: Request, task: dict, filing: _Filing) -> dict:
    provenance = (
        f'Intake provenance: GitHub issue #{filing.issue_number} ({filing.issue_url}); '
        f'deduplication key `{filing.key}`.'
    )
    current = request('GET', '/api/tasks/' + quote(task['id'], safe=''))
    exists = any(event.get('kind') == 'comment' and provenance == (event.get('body') or '')
                 for event in current.get('events', [])) if isinstance(current, dict) else False
    if not exists:
        request('POST', '/api/tasks/' + quote(task['id'], safe='') + '/comments', {'body': provenance})
    return _verify_duplicate_provenance(request, task['id'], filing.project_id, filing.key, filing.issue_url)


def _possible_duplicate_response(number: int, candidates: list) -> dict:
    return {
        'status': 'possible_duplicate',
        'issue_number': number,
        'candidates': [{'id': t['id'], 'title': t['title'], 'status': t['status']} for t in candidates[:10]],
        'message': 'Confirm one matching ticket for provenance or confirm_new=true before creating another ticket.',
    }


def _resolve_task(request: Request, args: dict, issue: _Issue, project_id: str) -> _Resolved | dict:
    """Find, reuse or create the Workbench ticket; returns a response dict when the caller must decide first."""
    parsed = issue.parsed
    number = issue.number
    key = f'github:{REPOSITORY}#{number}'
    exact, candidates = _duplicates(request, project_id, parsed, key)
    if INTAKE_LABEL not in issue.labels and CLARIFICATION_LABEL not in issue.labels and not exact:
        raise IntakeError(
            'Issue is not open with an intake label and has no previously filed intake key; no action was taken.'
        )
    if exact:
        if len(exact) > 1:
            raise IntakeError(
                'Workbench contains multiple tickets with this intake key; manual reconciliation is required.'
            )
        return _Resolved(exact[0], 'reused', False)
    selected_duplicate = args.get('duplicate_task_id')
    if candidates and selected_duplicate is None and args.get('confirm_new') is not True:
        return _possible_duplicate_response(number, candidates)
    if selected_duplicate is None:
        return _Resolved(_create_task(request, parsed, project_id, key, number), 'created', False)
    task = next((t for t in candidates if t.get('id') == selected_duplicate), None)
    if not task:
        raise IntakeError('duplicate_task_id must identify one of the returned possible duplicates.')
    filing = _Filing(project_id, key, number, parsed['url'])
    return _Resolved(_reuse_duplicate(request, task, filing), 'reused', True)


def _receipt_pending(number: int, task: dict, message: str) -> dict:
    return {'status': 'receipt_pending', 'issue_number': number, 'task_id': task['id'], 'message': message}


def _receipt_matches(receipt: dict, key: str, task: dict, expected_url: str) -> bool:
    return receipt['key'] == key and receipt['task_id'] == task['id'] and receipt['url'] == expected_url


def _post_receipt(
    github: GitHubCLI, number: int, task: dict, filing: _Filing, outcome: str
) -> tuple[dict | None, dict | None]:
    """Post the receipt comment. Returns (pending response, verified receipt); at most one is set."""
    key = filing.key
    expected_url = _task_url(task)
    # Re-read immediately before the external mutation. A second coordinator
    # may have posted or changed a receipt while this invocation was working.
    current_issue = github.get_issue(number)
    if current_issue.get('number') != number or not _is_open(current_issue):
        message = 'Workbench filing is verified; issue state changed before the receipt could be posted.'
        return _receipt_pending(number, task, message), None
    current_parsed = parse_issue(current_issue)
    if current_parsed['secret_detected']:
        message = (
            'Workbench filing is verified; new sensitive issue content requires private remediation before receipt.'
        )
        return _receipt_pending(number, task, message), None
    latest_state, latest_receipt = _read_receipt(current_parsed)
    if latest_state == 'valid':
        if not _receipt_matches(latest_receipt, key, task, expected_url):
            raise IntakeError('A conflicting receipt appeared during import; no issue was closed.')
        return None, None
    if latest_state in {'conflict', 'invalid'}:
        raise IntakeError('A partial or conflicting receipt appeared during import; no issue was closed.')
    # Clear a resolved clarification label only after the Workbench write
    # is verified; the receipt/close operation is safely retryable.
    github.add_comment(number, _receipt_comment(task, outcome, key))
    verified_state, verified_receipt = _read_receipt(parse_issue(github.get_issue(number)))
    if verified_state != 'valid' or not _receipt_matches(verified_receipt, key, task, expected_url):
        message = 'Workbench filing is verified, but the GitHub receipt could not be read back exactly.'
        return _receipt_pending(number, task, message), None
    return None, verified_receipt


def _close_if_open(github: GitHubCLI, issue: _Issue, task: dict) -> dict | None:
    """Close the issue once the receipt is verified; returns a pending response if closure is unconfirmed."""
    number = issue.number
    if issue.state != 'OPEN':
        return None
    current = github.get_issue(number)
    if _is_open(current):
        github.close(number)
        current = github.get_issue(number)
    if str(current.get('state', 'OPEN')).upper() != 'CLOSED':
        return _receipt_pending(
            number, task, 'Receipt is verified; issue closure was not confirmed. Retry the same issue to reconcile.'
        )
    return None


def _file_and_receipt(github: GitHubCLI, issue: _Issue, resolved: _Resolved, filing: _Filing) -> dict:
    number = issue.number
    task = resolved.task
    receipt_state, receipt = _read_receipt(issue.parsed)
    if receipt_state == 'conflict':
        raise IntakeError(
            'Conflicting GitHub receipt comments require manual reconciliation; no new receipt was posted.'
        )
    expected_url = _task_url(task)
    if receipt_state == 'valid':
        if not _receipt_matches(receipt, filing.key, task, expected_url):
            raise IntakeError('Existing receipt does not match the verified Workbench task; no issue was closed.')
    else:
        pending, receipt = _post_receipt(github, number, task, filing, resolved.filing_outcome)
        if pending:
            return pending
    # Labels are cleared only after the receipt has been read back. If this or
    # closing fails, the receipt branch above safely resumes the same ticket.
    github.edit_labels(number, remove=[CLARIFICATION_LABEL])  # keep intake label for discoverability
    pending = _close_if_open(github, issue, task)
    if pending:
        return pending
    return {'status': 'filed', 'issue_number': number, 'task_id': task['id'],
            'project_id': filing.project_id,
            'filing_outcome': receipt['outcome'] if receipt else resolved.filing_outcome,
            'key': filing.key, 'workbench_ticket_url': expected_url, 'issue_state': 'CLOSED'}


def _load_issue(args: dict, github: GitHubCLI) -> _Issue:
    number = _issue_number(args.get('issue_number'))
    raw = github.get_issue(number)
    if raw.get('number') != number:
        raise IntakeError('GitHub returned a different issue number; no action was taken.')
    parsed = parse_issue(raw)
    return _Issue(number, str(raw.get('state', 'OPEN')).upper(), _labels(parsed), parsed)


def _import_issue(
    args: dict, request: Request, github: GitHubCLI, issue: _Issue, receipt: tuple[str, dict | None]
) -> dict:
    parsed = issue.parsed
    number = issue.number
    receipt_state, existing_receipt = receipt
    if issue.state != 'OPEN':
        return {'status': 'closed_issue', 'issue_number': number, 'receipt_state': receipt_state,
                'receipt': existing_receipt, 'message': 'Closed issues are never refiled automatically.'}
    if receipt_state in {'conflict', 'invalid'}:
        raise IntakeError('A partial or conflicting receipt exists; manual reconciliation is required.')
    if receipt_state == 'valid':
        return _refile_receipted_issue(request, github, issue, existing_receipt)
    if parsed['validation_failures']:
        field = parsed['validation_failures'][0]
        return _ask_for_clarification(github, parsed, field, _validation_question(field))
    project_id = _require_project(request, args)
    resolved = _resolve_task(request, args, issue, project_id)
    if isinstance(resolved, dict):
        return resolved
    filing = _Filing(project_id, f'github:{REPOSITORY}#{number}', number, parsed['url'])
    task = resolved.task
    if not isinstance(task, dict) or not isinstance(task.get('id'), str):
        raise IntakeError('Workbench returned no ticket ID; reconcile the intake key before retrying.')
    if not resolved.duplicate_reuse:
        task = _verify_task(request, task['id'], filing, parsed['original_request'])
    return _file_and_receipt(github, issue, resolved._replace(task=task), filing)


def process_intake(args: dict, request: Request, github: GitHubCLI | None = None) -> dict:
    """Run list/inspect/import operations. External mutations require operation=import."""
    github = github or GitHubCLI()
    operation = args.get('operation')
    if operation == 'list':
        return _list_issues(github)
    if operation not in {'inspect', 'import'}:
        raise IntakeError('operation must be list, inspect or import.')
    if operation == 'import':
        _workbench_base_url()
    issue = _load_issue(args, github)
    receipt = _read_receipt(issue.parsed)
    _check_operation_allowed(operation, issue, receipt[0])
    if issue.parsed['secret_detected']:
        return _secret_detected_response(github, operation, issue)
    if operation == 'inspect':
        return {'status': 'ok', **issue.parsed}
    return _import_issue(args, request, github, issue, receipt)
