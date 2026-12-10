#!/usr/bin/env python3
"""Freeze local writes and prepare a verified, private NAS data handoff.

This is an application backup operation. Keg performs all service registration,
deployment, data restore, routing and release management.
"""
import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from workbench.store import Store


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',type=Path,default=Path('data/workbench.db'))
    parser.add_argument('--output',type=Path,default=Path('data/onboarding'))
    parser.add_argument('--url',default='https://workbench.example.test')
    args=parser.parse_args()
    store=Store(args.database)
    stamp=datetime.now(timezone.utc).isoformat()
    state=args.database.with_name('agent-backend.json')
    # Take the write lock before creating the freeze. Store transactions recheck it
    # after acquiring this lock, so queued agent writes cannot cross the freeze.
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        temporary=state.with_suffix('.tmp')
        temporary.write_text(
            json.dumps(
                {
                    'mode': 'frozen',
                    'frozen_at': stamp,
                    'intended_url': args.url,
                    'reason': 'Priority-one NAS onboarding; authoritative cutover pending.',
                },
                indent=2,
            )
            + '\n'
        )
        temporary.chmod(0o600)
        temporary.replace(state)
    args.output.mkdir(parents=True,exist_ok=True)
    args.output.chmod(0o700)
    destination=args.output/'workbench.db'
    store.backup(destination)
    manifest={'created_at':stamp,'source_db':str(args.database.resolve()),'snapshot':'workbench.db',
              'sha256':hashlib.sha256(destination.read_bytes()).hexdigest(),'size':destination.stat().st_size,
              'intended_url':args.url,'deployed':False,'source_writes_frozen':True,
              'restore_owner':'Keg infrastructure worker / INFRA-2','counts':{}}
    with sqlite3.connect('file:'+str(destination.resolve())+'?mode=ro',uri=True) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        manifest['schema_version']=db.execute('PRAGMA user_version').fetchone()[0]
        for table in ('projects','tasks','documents','document_revisions','document_reviews','artifacts','events'):
            manifest['counts'][table]=db.execute('SELECT count(*) FROM '+table).fetchone()[0]
        manifest['counts']['memories']=db.execute("SELECT count(*) FROM documents WHERE kind='memory'").fetchone()[0]
        for digest,content in db.execute('SELECT sha256,content FROM artifacts'):
            assert hashlib.sha256(content).hexdigest()==digest,'Artifact integrity check failed'
    key=args.database.parent/'access-key'
    if key.exists():
        shutil.copyfile(key,args.output/'access-key')
        (args.output/'access-key').chmod(0o600)
        manifest['private_credential_file']='access-key'
    manifest['restore_instructions'] = [
        'Verify snapshot SHA-256, integrity, foreign keys, row counts and artifact digests before restore.',
        'Keg owns registration/deployment/volume restore; do not upload snapshot or credential in image build inputs.',
        'Restore workbench.db and private access-key into /data UID/GID 1000 while service is stopped or before '
        'accepting writes; remove only obsolete WAL/SHM from the destination as part of controlled restore.',
        'Do not copy agent-backend.json into the NAS runtime. It freezes the old local source only.',
        'Start through Keg, verify counts and authenticated UI/API at assigned URL, and configure Keg Workbench '
        'integration privately.',
        'Switch Codex/MCP clients to URL/token-file mode; leave the local staging source frozen. Do not silently fall '
        'back.',
        'Record job/release/config IDs and health/data evidence; only then complete INFRA-2 and resume BENCH-1.',
    ]
    file=args.output/'manifest.json'
    file.write_text(json.dumps(manifest,indent=2)+'\n')
    file.chmod(0o600)
    args.database.chmod(0o600)
    print('Prepared private onboarding handoff:',args.output)
    print('Source writes frozen. Data counts:',json.dumps(manifest['counts'],sort_keys=True))
    print('Snapshot SHA-256:',manifest['sha256'])
    print('Not deployed. Restore and URL verification must be performed through Keg from a network-enabled worker.')

if __name__=='__main__':
    main()
