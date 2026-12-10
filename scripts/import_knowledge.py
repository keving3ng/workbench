#!/usr/bin/env python3
"""Import project docs/artifacts/task lists with provenance; default is a preview.

This does not change other repositories. cutover_sources.py handles verified,
explicit source cutovers after the Workbench service is available.
"""

import argparse
import base64
import hashlib
import json
import mimetypes
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workbench.store import Store

MAX_FILE_CHARS = 1000000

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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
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
    args = parser.parse_args()
    store = Store(args.database)
    if args.apply:
        store.backup(
            args.database.parent
            / 'backups'
            / ('before-knowledge-import-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.db')
        )
    report = {
        'created_at': datetime.now(timezone.utc).isoformat(),
        'applied': args.apply,
        'documents': [],
        'artifacts': [],
        'tasks': [],
        'skipped': [],
    }
    for project in json.loads(args.inventory.read_text())['projects']:
        root = Path(project['path'])
        key = project['key']
        commit = git(root, 'rev-parse', 'HEAD').decode().strip() or None
        for rel in candidates(root):
            raw = (root / rel).read_bytes()
            name = str(rel)
            digest = hashlib.sha256(raw).hexdigest()
            if SECRET.search(raw):
                report['skipped'].append(
                    {'project_id': key, 'path': name, 'reason': 'Possible credential material; content not imported.'}
                )
                continue
            if not raw:
                continue
            source = {
                'repository': str(root),
                'path': name,
                'git_revision': commit,
                'sha256': digest,
                'working_tree_modified': bool(git(root, 'status', '--porcelain', '--', name)),
                'imported_at': report['created_at'],
                'historical': True,
            }
            record = {
                'project_id': key,
                'repository': str(root),
                'path': name,
                'sha256': digest,
                'git_revision': commit,
            }
            source_key = hashlib.sha256((str(root) + ':' + name).encode()).hexdigest()
            if rel.suffix.lower() in TEXT:
                try:
                    content = raw.decode('utf-8')
                except UnicodeDecodeError:
                    report['skipped'].append({**record, 'reason': 'Non UTF-8 text'})
                    continue
                if len(content) > MAX_FILE_CHARS:
                    report['skipped'].append({**record, 'reason': 'Document exceeds 1 million characters'})
                    continue
                kind = 'memory' if rel.name in ROOT_MEMORY or 'memory' in rel.stem.lower() else 'document'
                title = (project['name'] + ' · ' + name)[-300:]
                payload = {
                    'project_id': key,
                    'title': title,
                    'content': content,
                    'kind': kind,
                    'source': source,
                    'source_key': 'repo-doc:' + source_key,
                }
                doc = None
                if args.apply:
                    with store.connect() as db:
                        existing = db.execute(
                            'SELECT id,version,content,title,kind,source FROM documents WHERE source_key=?',
                            (payload['source_key'],),
                        ).fetchone()
                    if existing:
                        if existing['content'] == content and existing['title'] == title and existing['kind'] == kind:
                            doc = store.document_detail(existing['id'])
                        else:
                            # Do not overwrite a document edited in Workbench after import.
                            old_source = json.loads(existing['source'])
                            if hashlib.sha256(existing['content'].encode()).hexdigest() != old_source.get('sha256'):
                                report['skipped'].append(
                                    {
                                        **record,
                                        'reason': (
                                            'Workbench document changed independently; resolve conflict manually.'
                                        ),
                                    }
                                )
                                continue
                            doc = store.save_document(
                                {**payload, 'version': existing['version']}, 'knowledge-import', existing['id']
                            )
                    else:
                        doc = store.save_document(payload, 'knowledge-import')
                    assert hashlib.sha256(doc['content'].encode()).hexdigest() == digest
                    record['id'] = doc['id']
                    record['revision'] = doc['revision']
                # Machine bootstrap/consumer READMEs remain local; other prose can become pointers after service
                # verification.
                record['cutover_eligible'] = (
                    rel.name not in ROOT_MEMORY
                    and rel.name.lower() not in ('readme.md', 'license.md', 'changelog.md')
                    and rel.parts[0] not in ('templates', 'skills', 'runbooks')
                )
                report['documents'].append(record)
                if TRACKING.search(name):
                    for line_number, line in enumerate(content.splitlines(), 1):
                        item = re.match(r'^\s*[-*+]\s+\[([ xX])\]\s+(.+)$', line)
                        if not item:
                            continue
                        done = item[1].lower() == 'x'
                        title = re.sub(r'[*`]+', '', item[2]).strip()[:280]
                        if not title:
                            continue
                        task_source = {
                            **source,
                            'document_id': doc['id'] if doc else None,
                            'document_revision': doc['revision'] if doc else None,
                            'line': line_number,
                            'imported_checkbox': item[1],
                        }
                        ticket = {
                            'project_id': key,
                            'work_type': 'planned',
                            'title': title,
                            'status': 'done' if done else 'needs_spec',
                            'description': f'Imported task tracking from {root / rel}:{line_number}. Source document: '
                            + (doc['id'] if doc else 'pending import')
                            + '\n\n'
                            + line.strip()
                            + (
                                '\n\nHistorical source state only. Verify current code and user intent before '
                                'starting; this import does not authorize deployment or revive old work.'
                            ),
                            'acceptance': (
                                'Reconcile this source item with current implementation and record evidence before '
                                'acting or changing its status.'
                            ),
                            'result': (
                                'Recorded as completed in the original source checklist; historical completion has not '
                                'been reverified.'
                            )
                            if done
                            else '',
                            'labels': ['imported', 'historical'] + ([] if done else ['needs-triage']),
                            'source': task_source,
                            'idempotency_key': 'repo-task:'
                            + source_key
                            + ':'
                            + str(line_number)
                            + ':'
                            + hashlib.sha256(title.encode()).hexdigest()[:16],
                        }
                        entry = {'project_id': key, 'path': name, 'line': line_number, 'status': ticket['status']}
                        if args.apply:
                            entry['id'] = store.create_task(ticket, 'knowledge-import')['id']
                        report['tasks'].append(entry)
            else:
                if len(raw) > 10 * 1024 * 1024:
                    report['skipped'].append({**record, 'reason': 'Artifact exceeds 10 MiB'})
                    continue
                if args.apply:
                    artifact = store.save_artifact(
                        {
                            'project_id': key,
                            'filename': rel.name,
                            'mime_type': mimetypes.guess_type(name)[0] or 'application/octet-stream',
                            'content_base64': base64.b64encode(raw).decode(),
                            'source': source,
                            'source_key': 'repo-artifact:' + source_key + ':' + digest,
                        },
                        'knowledge-import',
                    )
                    record['id'] = artifact['id']
                report['artifacts'].append(record)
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
