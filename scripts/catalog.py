#!/usr/bin/env python3
"""Discover all local projects; optionally register them and file Keg migration work."""
import argparse
import json
import os
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from workbench.client import request
from workbench.discovery import discover, migration_task
from workbench.store import Store


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path.home()/'code')
    parser.add_argument('--machine',default=socket.gethostname())
    parser.add_argument('--apply',action='store_true')
    parser.add_argument(
        '--policy',
        type=Path,
        default=Path(
            os.environ.get(
                'WORKBENCH_CATALOG_POLICY', Path(__file__).resolve().parents[1] / 'data' / 'catalog-policy.json'
            )
        ),
        help=(
            'Explicit curated project and migration allowlist (default: $WORKBENCH_CATALOG_POLICY or '
            'data/catalog-policy.json; see catalog-policy.example.json)'
        ),
    )
    parser.add_argument('--migration-tasks',action='store_true')
    parser.add_argument('--database',type=Path,help='Explicit offline Workbench DB; otherwise use the API')
    parser.add_argument(
        '--report',
        type=Path,
        help='Write discovery/import results as JSON (no credentials); this is the inventory import_knowledge.py reads',
    )
    args=parser.parse_args()
    catalog=discover(args.root)
    policy=json.loads(args.policy.read_text())
    if (
        policy.get('schema_version') != 1
        or policy.get('default') != 'exclude'
        or not isinstance(policy.get('projects'), dict)
    ):
        raise ValueError('Policy must explicitly list projects and default to exclude')
    allowed=policy['projects']
    catalog['excluded_projects'] = [
        {
            'path': p['relative_path'],
            'reason': 'Outside the curated set of current personal projects; no registration or deployment task.',
        }
        for p in catalog['projects']
        if p['relative_path'] not in allowed
    ]
    catalog['projects']=[p for p in catalog['projects'] if p['relative_path'] in allowed]
    for project in catalog['projects']:
        rule=allowed[project['relative_path']]
        if type(rule.get('migration')) is not bool:
            raise ValueError('Each policy entry needs a boolean migration decision')
        project['catalog_policy']=rule
    catalog['discovered_at']=datetime.now(timezone.utc).isoformat()
    store=Store(args.database) if args.database and args.apply else None
    if store and args.database.exists():
        stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        store.backup(args.database.parent/'backups'/f'pre-catalog-{stamp}.db')
    existing=(store.projects() if store else request('GET','/api/projects')['items']) if args.apply else []
    by_key={p['id']:p for p in existing}
    for project in catalog['projects']:
        match=next((p for p in existing if project['path'] in p['locations'].values()),None)
        if match:
            project['key']=match['id']
        old=by_key.get(project['key'])
        if old and not match and project['path'] not in old['locations'].values():
            # Never silently route a different repository to an existing key.
            import hashlib
            project['key']=project['key'][:11]+'_'+hashlib.sha256(project['relative_path'].encode()).hexdigest()[:4]
            old=by_key.get(project['key'])
            if old and project['path'] not in old['locations'].values():
                raise RuntimeError('Project key collision: '+project['key'])
        data = {
            'id': project['key'],
            'name': project['name'],
            'description': project['description'],
            'repo_url': project['repo_url'],
            'locations': {args.machine: project['path']},
            'instructions': (
                f"Canonical checkout on {args.machine}: {project['path']}. Read "
                "root and nested AGENTS.md/CLAUDE.md and inspect git status; "
                "preserve existing edits. Keg owns infrastructure; Workbench "
                "owns tasks and claims. Do not assume the NAS can access this "
                f"local checkout. Classification: {project['strategy']}; {project['phase']}."
            )
            + (
                ' Related Git worktrees (same project): ' + ', '.join(project['related_checkouts'])
                if project['related_checkouts']
                else ''
            ),
        }
        if args.apply and not old:
            registered=store.save_project(data,'project-discovery') if store else request('POST','/api/projects',data)
            by_key[registered['id']]=registered
            existing.append(registered)
        if args.apply and args.migration_tasks and project['catalog_policy']['migration']:
            body=migration_task(project)
            ticket=store.create_task(body,'project-discovery') if store else request('POST','/api/tasks',body)
            project['migration_task']={'id':ticket['id'],'status':ticket['status'],'title':ticket['title']}
        print(('Registered' if args.apply else 'Discovered')+f" {project['key']}: {project['relative_path']}"+
              (' → '+project['migration_task']['id'] if project.get('migration_task') else ''))
    if args.report:
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(json.dumps(catalog,indent=2)+'\n')
    print(
        f"{len(catalog['projects'])} canonical projects; {len(catalog['aliases'])} "
        f"related worktrees; {len(catalog['excluded_roots'])} non-project roots "
        f"accounted for; {len(catalog['excluded_projects'])} unselected project candidates excluded."
    )

if __name__=='__main__':
    main()
