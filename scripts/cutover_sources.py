#!/usr/bin/env python3
"""Replace imported prose with Workbench pointers after verifying the live copy.

Preview is local and read-only. --apply requires a reachable authenticated service,
matching source hashes and unchanged imported content. Bootstrap docs stay local.
"""
import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from workbench.client import request

ROOT=Path(__file__).resolve().parents[1]

Planned = tuple[dict, Path, str, bytes]


def pointer_text(record: dict, url: str) -> str:
    return (
        f"# Documentation moved to Workbench\n\nProject: `{record['project_id']}`\n\nCanonical "
        f"document: [{record['id']}]({url.rstrip('/')}/#{record['id']})\n\nAgents: "
        "use Workbench's `document` tool with this ID. The original content, "
        "source revision and hash are retained in its revision history.\n"
    )


def plan_record(record: dict, url: str) -> Planned | None:
    """Verify one candidate against disk and the live copy; None when it is already a pointer."""
    root=Path(record['repository']).resolve()
    path=root/record['path']
    if path.is_symlink() or not path.resolve().is_relative_to(root):
        raise SystemExit('Unsafe source path: '+str(path))
    content=path.read_bytes()
    digest=hashlib.sha256(content).hexdigest()
    pointer=pointer_text(record, url)
    if content==pointer.encode():
        return None
    if digest!=record['sha256']:
        raise SystemExit('Source changed after import; reimport/reconcile first: '+str(path))
    doc=request('GET','/api/documents/'+record['id'])
    if doc['project_id']!=record['project_id'] or hashlib.sha256(doc['content'].encode()).hexdigest()!=digest:
        raise SystemExit('Live Workbench copy differs; resolve before cutover: '+record['id'])
    return (record,path,pointer,content)


def back_up(planned: list[Planned], backup: Path) -> None:
    for record,_path,_pointer,content in planned:
        target=backup/record['project_id']/record['path']
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(content)


def write_pointers(planned: list[Planned]) -> list[str]:
    """Recheck immediately before each write; a local edit is never overwritten."""
    changed=[]
    for _record,path,pointer,content in planned:
        if path.read_bytes()!=content:
            raise SystemExit('Source changed during cutover; backups retained: '+str(path))
        path.write_text(pointer)
        changed.append(str(path))
    return changed


def validate_url(url: str | None) -> None:
    if not url:
        raise SystemExit('--url is required; source cutover must verify the live Workbench copy')
    parsed=urlsplit(url)
    if parsed.scheme!='https' and not (parsed.scheme=='http' and parsed.hostname in ('127.0.0.1','localhost')):
        raise SystemExit('Use HTTPS or a loopback HTTP URL')


def print_preview(count: int) -> None:
    print(
        f'{count} imported prose files can become pointers after live '
        'verification. Bootstrap/README/instruction files remain local.'
    )
    print(
        'Preview only. Use --apply --url https://workbench.example.test once that service is running with this '
        'imported database.'
    )


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',type=Path,default=ROOT/'data/knowledge-import.json')
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--url')
    parser.add_argument('--token-file',type=Path,default=ROOT/'data/access-key')
    args=parser.parse_args()
    manifest=json.loads(args.manifest.read_text())
    if not manifest.get('applied'):
        raise SystemExit('Import the documents before cutting over source files')
    records=[r for r in manifest['documents'] if r.get('cutover_eligible')]
    if not args.apply:
        print_preview(len(records))
        return
    validate_url(args.url)
    os.environ.pop('WORKBENCH_DB',None)
    os.environ['WORKBENCH_URL']=args.url.rstrip('/')
    os.environ['WORKBENCH_TOKEN_FILE']=str(args.token_file)
    # Verify every candidate first. Any conflict stops before changing repository files.
    planned=[p for p in (plan_record(r, args.url) for r in records) if p]
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    backup=ROOT/'data/source-backups'/stamp
    back_up(planned, backup)
    changed=write_pointers(planned)
    (backup/'cutover.json').write_text(json.dumps({'changed':changed,'url':args.url},indent=2)+'\n')
    print(
        f'Cut over {len(changed)} verified source docs. Original bytes backed '
        f'up under {backup}. No Git commit or push performed.'
    )


if __name__=='__main__':
    main()
