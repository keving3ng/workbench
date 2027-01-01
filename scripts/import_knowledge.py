#!/usr/bin/env python3
import argparse
import base64
import hashlib
import json
import mimetypes
import os
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.cutover_sources import starts_with_pointer
from workbench.store import Store
from workbench.verified_done import PROOF_HEADER, PROOF_LINE_NAMES

MAX_FILE_CHARS = 1000000
MAX_ARTIFACT_BYTES = 10 * 1024 * 1024

TEXT = {'.md', '.mdx', '.rst', '.txt'}
ARTIFACT = {
    '.pdf',
    '.png',
    '.jpg',
    '.jpeg',
    '.gif',
    '.webp',
    '.svg',
    '.json',
    '.yaml',
    '.yml',
    '.csv',
    '.drawio',
    '.mmd',
}
ROOT_MEMORY = {'AGENTS.md', 'CLAUDE.md', 'MEMORY.md', 'conventions.md', 'tools.md', 'workspace-router.md'}
EXCLUDE = {
    'node_modules',
    '.git',
    '.venv',
    'venv',
    'vendor',
    'dist',
    'build',
    'data',
    'local',
    'keys',
    '.tools',
    '.claude',
    '.codex',
    '.agents',
    'logs',
    'backups',
}
TRACKING = re.compile(r'(^|[/_.-])(todo|backlog|roadmap|progress|suggestions|inbox|work.queue|tasks)([/_.-]|$)', re.I)
SECRET = re.compile(
    rb'-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----|\b(?:ghp_[A-Za-z0-9]{25,}|github_pat_[A-Za-z0-9_]{30,'
    rb'}|sk-(?:proj-)?[A-Za-z0-9_-]{30,}|AKIA[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{20,})'
)


def git(root: Path, *args: str) -> bytes:
    result = subprocess.run(['git', '-C', str(root), *args], capture_output=True, check=False)
    return result.stdout if result.returncode == 0 else b''


def candidates(root: Path) -> list[Path]:
    tracked = git(root, 'ls-files', '-z')
    if (root / '.git').exists():
        paths = [Path(p.decode()) for p in tracked.split(b'\0') if p]
    else:
        paths = [p.relative_to(root) for p in root.rglob('*') if p.is_file() and not p.is_symlink()]
    selected = []
    for rel in sorted(paths):
        if any(p in EXCLUDE for p in rel.parts) or any(p.startswith('.env') for p in rel.parts):
            continue
        if rel.suffix.lower() not in TEXT and not (
            rel.parts[0] in ('docs', 'notes', 'research', '.planning') and rel.suffix.lower() in ARTIFACT
        ):
            continue
        path = root / rel
        if not path.is_file() or path.is_symlink():
            continue
        if not path.resolve().is_relative_to(root.resolve()):
            continue
        selected.append(rel)
    return selected


@dataclass
class FileImport:
    project: dict
    root: Path
    rel: Path
    raw: bytes
    digest: str
    source: dict
    record: dict
    source_key: str

    @property
    def name(self) -> str:
        return str(self.rel)


def cutover_eligible(rel: Path) -> bool:
    return (
        rel.name not in ROOT_MEMORY
        and rel.name.lower() not in ('readme.md', 'license.md', 'changelog.md')
        and rel.parts[0] not in ('templates', 'skills', 'runbooks')
    )


def task_description(fi: FileImport, doc: dict | None, line_number: int, line: str) -> str:
    return (
        f'Imported task tracking from {fi.root / fi.rel}:{line_number}. Source document: '
        + (doc['id'] if doc else 'pending import')
        + '\n\n'
        + line.strip()
        + (
            '\n\nHistorical source state only. Verify current code and user intent before '
            'starting; this import does not authorize deployment or revive old work.'
        )
    )


def task_title(item: re.Match[str]) -> str:
    return re.sub(r'[*`]+', '', item[2]).strip()[:280]


def title_hash(title: str) -> str:
    return hashlib.sha256(title.encode()).hexdigest()[:16]


def task_ticket(fi: FileImport, doc: dict | None, line_number: int, item: re.Match[str], occurrence: int) -> dict:
    done = item[1].lower() == 'x'
    title = task_title(item)
    task_source = {
        **fi.source,
        'document_id': doc['id'] if doc else None,
        'document_revision': doc['revision'] if doc else None,
        'line': line_number,
        'imported_checkbox': item[1],
    }
    completed = (
        'Recorded as completed in the original source checklist; historical completion has not been reverified.'
    )
    reasons = dict.fromkeys(PROOF_LINE_NAMES, 'n/a: imported from a source checklist that records no evidence')
    reasons['not verified'] = 'whether this item was really completed'
    proof = '\n'.join(['', '', PROOF_HEADER, *(f'{name}: {reason}' for name, reason in reasons.items())])
    return {
        'project_id': fi.project['key'],
        'work_type': 'planned',
        'title': title,
        'status': 'done' if done else 'needs_spec',
        'description': task_description(fi, doc, line_number, item.string),
        'acceptance': (
            'Reconcile this source item with current implementation and record evidence before '
            'acting or changing its status.'
        ),
        'result': completed + proof if done else '',
        'labels': ['imported', 'historical'] + ([] if done else ['needs-triage']),
        'source': task_source,
        'idempotency_key': 'repo-task:'
        + fi.source_key
        + ':'
        + title_hash(title)
        + ':'
        + str(occurrence),
    }


class Importer:
    def __init__(self, store: Store, apply: bool, created_at: str) -> None:
        self.store = store
        self.apply = apply
        self.report: dict = {
            'created_at': created_at,
            'applied': apply,
            'documents': [],
            'artifacts': [],
            'tasks': [],
            'skipped': [],
        }

    def skip(self, record: dict, reason: str) -> None:
        self.report['skipped'].append({**record, 'reason': reason})

    def prepare(self, project: dict, root: Path, commit: str | None, rel: Path) -> FileImport | None:
        raw = (root / rel).read_bytes()
        name = str(rel)
        digest = hashlib.sha256(raw).hexdigest()
        key = project['key']
        if SECRET.search(raw):
            self.skip({'project_id': key, 'path': name}, 'Possible credential material; content not imported.')
            return None
        if not raw:
            return None
        source = {
            'repository': str(root),
            'path': name,
            'git_revision': commit,
            'sha256': digest,
            'working_tree_modified': bool(git(root, 'status', '--porcelain', '--', name)),
            'imported_at': self.report['created_at'],
            'historical': True,
        }
        record = {'project_id': key, 'repository': str(root), 'path': name, 'sha256': digest, 'git_revision': commit}
        source_key = hashlib.sha256((str(root) + ':' + name).encode()).hexdigest()
        return FileImport(project, root, rel, raw, digest, source, record, source_key)

    def sync_document(self, fi: FileImport, payload: dict) -> dict | None:
        with self.store.connect() as db:
            existing = db.execute(
                'SELECT id,version,content,title,kind,source FROM documents WHERE source_key=?',
                (payload['source_key'],),
            ).fetchone()
        if not existing:
            return self.store.save_document(payload, 'knowledge-import')
        if (
            existing['content'] == payload['content']
            and existing['title'] == payload['title']
            and existing['kind'] == payload['kind']
        ):
            return self.store.document_detail(existing['id'])
        old_source = json.loads(existing['source'])
        if hashlib.sha256(existing['content'].encode()).hexdigest() != old_source.get('sha256'):
            self.skip(fi.record, 'Workbench document changed independently; resolve conflict manually.')
            return None
        return self.store.save_document(
            {**payload, 'version': existing['version']}, 'knowledge-import', existing['id']
        )

    def line_keyed_task_ids(self, fi: FileImport, digest: str) -> list[str]:
        prefix = f'repo-task:{fi.source_key}:'
        with self.store.connect() as db:
            rows = db.execute(
                'SELECT id,idempotency_key FROM tasks WHERE idempotency_key LIKE ?', (f'{prefix}%:{digest}',)
            ).fetchall()
        by_line = sorted((int(row['idempotency_key'][len(prefix) :].split(':')[0]), row['id']) for row in rows)
        return [task_id for _, task_id in by_line]

    def import_task(self, fi: FileImport, ticket: dict, digest: str, occurrence: int) -> str:
        line_keyed = self.line_keyed_task_ids(fi, digest)
        if occurrence < len(line_keyed):
            return line_keyed[occurrence]
        return self.store.import_historical_task(ticket, 'knowledge-import')['id']

    def import_tasks(self, fi: FileImport, content: str, doc: dict | None) -> None:
        seen: Counter[str] = Counter()
        for line_number, line in enumerate(content.splitlines(), 1):
            item = re.match(r'^\s*[-*+]\s+\[([ xX])\]\s+(.+)$', line)
            if not item or not task_title(item):
                continue
            digest = title_hash(task_title(item))
            occurrence = seen[digest]
            seen[digest] += 1
            ticket = task_ticket(fi, doc, line_number, item, occurrence)
            entry = {'project_id': fi.project['key'], 'path': fi.name, 'line': line_number, 'status': ticket['status']}
            if self.apply:
                entry['id'] = self.import_task(fi, ticket, digest, occurrence)
            self.report['tasks'].append(entry)

    def import_text(self, fi: FileImport) -> None:
        try:
            content = fi.raw.decode('utf-8')
        except UnicodeDecodeError:
            self.skip(fi.record, 'Non UTF-8 text')
            return
        if starts_with_pointer(content):
            self.skip(fi.record, 'Cut-over pointer; the Workbench document holds the text.')
            return
        if len(content) > MAX_FILE_CHARS:
            self.skip(fi.record, 'Document exceeds 1 million characters')
            return
        payload = {
            'project_id': fi.project['key'],
            'title': (fi.project['name'] + ' · ' + fi.name)[-300:],
            'content': content,
            'kind': 'memory' if fi.rel.name in ROOT_MEMORY or 'memory' in fi.rel.stem.lower() else 'document',
            'source': fi.source,
            'source_key': 'repo-doc:' + fi.source_key,
        }
        doc = None
        if self.apply:
            doc = self.sync_document(fi, payload)
            if doc is None:
                return
            assert hashlib.sha256(doc['content'].encode()).hexdigest() == fi.digest
            fi.record['id'] = doc['id']
            fi.record['revision'] = doc['revision']
        fi.record['cutover_eligible'] = cutover_eligible(fi.rel)
        self.report['documents'].append(fi.record)
        if TRACKING.search(fi.name):
            self.import_tasks(fi, content, doc)

    def import_artifact(self, fi: FileImport) -> None:
        if len(fi.raw) > MAX_ARTIFACT_BYTES:
            self.skip(fi.record, 'Artifact exceeds 10 MiB')
            return
        if self.apply:
            artifact = self.store.save_artifact(
                {
                    'project_id': fi.project['key'],
                    'filename': fi.rel.name,
                    'mime_type': mimetypes.guess_type(fi.name)[0] or 'application/octet-stream',
                    'content_base64': base64.b64encode(fi.raw).decode(),
                    'source': fi.source,
                    'source_key': 'repo-artifact:' + fi.source_key + ':' + fi.digest,
                },
                'knowledge-import',
            )
            fi.record['id'] = artifact['id']
        self.report['artifacts'].append(fi.record)

    def import_project(self, project: dict) -> None:
        root = Path(project['path'])
        commit = git(root, 'rev-parse', 'HEAD').decode().strip() or None
        for rel in candidates(root):
            fi = self.prepare(project, root, commit, rel)
            if fi is None:
                continue
            if rel.suffix.lower() in TEXT:
                self.import_text(fi)
            else:
                self.import_artifact(fi)


DESCRIPTION = """Import project docs/artifacts/task lists with provenance; default is a preview.

This does not change other repositories. cutover_sources.py handles verified,
explicit source cutovers after the Workbench service is available.
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument('--database', type=Path, default=Path('data/workbench.db'))
    parser.add_argument(
        '--inventory',
        type=Path,
        default=Path(
            os.environ.get(
                'WORKBENCH_PROJECT_INVENTORY', Path(__file__).resolve().parents[1] / 'data' / 'project-inventory.json'
            )
        ),
        help=(
            'Project inventory JSON written by catalog.py --report (default: $WORKBENCH_PROJECT_INVENTORY or '
            'data/project-inventory.json; see docs/project-inventory.example.json)'
        ),
    )
    parser.add_argument('--report', type=Path, default=Path('data/knowledge-import.json'))
    parser.add_argument('--apply', action='store_true')
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    store = Store(args.database)
    if args.apply:
        store.backup(
            args.database.parent
            / 'backups'
            / ('before-knowledge-import-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.db')
        )
    importer = Importer(store, args.apply, datetime.now(timezone.utc).isoformat())
    for project in json.loads(args.inventory.read_text())['projects']:
        importer.import_project(project)
    report = importer.report
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + '\n')
    print(
        ('Imported' if args.apply else 'Preview')
        + ': '
        + ', '.join(f'{len(report[k])} {k}' for k in ('documents', 'artifacts', 'tasks', 'skipped'))
    )
    print('Manifest:', args.report)


if __name__ == '__main__':
    main()
