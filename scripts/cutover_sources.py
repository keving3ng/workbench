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
        print(
            f'{len(records)} imported prose files can become pointers after live '
            'verification. Bootstrap/README/instruction files remain local.'
        )
        print(
            'Preview only. Use --apply --url https://workbench.example.test once that service is running with this '
            'imported database.'
        )
        return
    if not args.url:
        raise SystemExit('--url is required; source cutover must verify the live Workbench copy')
    parsed=urlsplit(args.url)
    if parsed.scheme!='https' and not (parsed.scheme=='http' and parsed.hostname in ('127.0.0.1','localhost')):
        raise SystemExit('Use HTTPS or a loopback HTTP URL')
    os.environ.pop('WORKBENCH_DB',None)
    os.environ['WORKBENCH_URL']=args.url.rstrip('/')
    os.environ['WORKBENCH_TOKEN_FILE']=str(args.token_file)
    # Verify every candidate first. Any conflict stops before changing repository files.
    planned=[]
    for record in records:
        root=Path(record['repository']).resolve()
        path=root/record['path']
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise SystemExit('Unsafe source path: '+str(path))
        content=path.read_bytes()
        digest=hashlib.sha256(content).hexdigest()
        pointer = (
            f"# Documentation moved to Workbench\n\nProject: `{record['project_id']}`\n\nCanonical "
            f"document: [{record['id']}]({args.url.rstrip('/')}/#{record['id']})\n\nAgents: "
            "use Workbench's `document` tool with this ID. The original content, "
            "source revision and hash are retained in its revision history.\n"
        )
        if content==pointer.encode():
            continue
        if digest!=record['sha256']:
            raise SystemExit('Source changed after import; reimport/reconcile first: '+str(path))
        doc=request('GET','/api/documents/'+record['id'])
        if doc['project_id']!=record['project_id'] or hashlib.sha256(doc['content'].encode()).hexdigest()!=digest:
            raise SystemExit('Live Workbench copy differs; resolve before cutover: '+record['id'])
        planned.append((record,path,pointer,content))
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    backup=ROOT/'data/source-backups'/stamp
    for record,path,pointer,content in planned:
        target=backup/record['project_id']/record['path']
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(content)
    # Recheck immediately before each write; a local edit is never overwritten.
    changed=[]
    for record,path,pointer,content in planned:
        if path.read_bytes()!=content:
            raise SystemExit('Source changed during cutover; backups retained: '+str(path))
        path.write_text(pointer)
        changed.append(str(path))
    (backup/'cutover.json').write_text(json.dumps({'changed':changed,'url':args.url},indent=2)+'\n')
    print(
        f'Cut over {len(changed)} verified source docs. Original bytes backed '
        f'up under {backup}. No Git commit or push performed.'
    )


if __name__=='__main__':
    main()
