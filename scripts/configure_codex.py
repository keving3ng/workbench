#!/usr/bin/env python3
import argparse
import json
import os
import re
import shutil
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import tomllib

ROOT=Path(__file__).resolve().parents[1]
START='<!-- workbench:managed:start -->'
END='<!-- workbench:managed:end -->'

def instructions(text: str) -> str:
    return '\n'+START+'\n'+text.strip()+'\n'+END+'\n'

def after_block(tail: str) -> str:
    stripped=tail.strip('\n')
    return '\n'+stripped+'\n' if stripped else ''

def replace_block(original: str, block: str) -> str:
    if START in original:
        if END not in original:
            raise ValueError('Unterminated managed instruction block')
        return original[:original.index(START)].rstrip()+'\n'+block+after_block(original[original.index(END)+len(END):])
    return original.rstrip()+'\n'+block

def other_settings(text: str) -> dict:
    settings=tomllib.loads(text)
    servers=settings.pop('mcp_servers',{})
    others={name:server for name,server in servers.items() if name!='workbench'}
    return {**settings,'mcp_servers':others} if others else settings

def config(original: str, database: Path | str, url: str, token_file: Path | str, connect_ip: str | None = None) -> str:
    before=other_settings(original)
    output=[]
    skip=False
    for line in original.splitlines(keepends=True):
        match=re.match(r'^\s*\[\[?(.+?)\]\]?\s*(?:#.*)?$',line)
        if match:
            skip=match[1]=='mcp_servers.workbench' or match[1].startswith('mcp_servers.workbench.')
        if not skip:
            output.append(line)
    env={'WORKBENCH_URL':url} if url else {'WORKBENCH_DB':str(database)}
    if url and connect_ip:
        import ipaddress
        ipaddress.ip_address(connect_ip)
        env['WORKBENCH_CONNECT_IP']=connect_ip
    block = (
        '\n[mcp_servers.workbench]\ncommand = '
        + json.dumps(sys.executable)
        + '\nargs = ['
        + json.dumps(str(ROOT / 'scripts/mcp.py'))
        + ']\nenv = { '
        + ', '.join(k + ' = ' + json.dumps(v) for k, v in env.items())
        + ' }\n'
    )
    result=''.join(output).rstrip()+'\n'+block
    parsed=tomllib.loads(result)
    assert parsed['mcp_servers']['workbench']['env']==env
    if other_settings(result)!=before:
        raise ValueError('Refusing to write the Codex config: settings outside the Workbench block would change')
    return result

def report_stale(targets: dict[Path, Callable[[str], str]]) -> int:
    stale = [
        path
        for path, transform in targets.items()
        if path.name != 'config.toml' and path.exists() and transform(path.read_text()) != path.read_text()
    ]
    for path in stale:
        print('managed block is stale: run configure_codex.py --apply ('+str(path)+')',file=sys.stderr)
    return 1 if stale else 0

DESCRIPTION = """Install a shared Workbench instruction block and Codex MCP; default previews.

Run outside the restricted Workbench-only session to edit ~/.codex and, optionally, a shared workspace router file.
Existing settings and instructions are preserved and backed up.
"""


def main() -> int:
    parser=argparse.ArgumentParser(description=DESCRIPTION)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--apply',action='store_true')
    mode.add_argument(
        '--check',
        action='store_true',
        help='Exit 1 if an installed managed instruction block differs from the template; changes nothing',
    )
    parser.add_argument('--codex-home',type=Path,default=Path.home()/'.codex')
    parser.add_argument(
        '--router',
        type=Path,
        default=Path(os.environ['WORKBENCH_ROUTER_FILE']) if os.environ.get('WORKBENCH_ROUTER_FILE') else None,
        help=(
            'Optional shared router/instructions file to update too (default: $WORKBENCH_ROUTER_FILE, otherwise '
            'skipped)'
        ),
    )
    parser.add_argument('--url',help='Switch to the authoritative NAS URL instead of local database mode')
    parser.add_argument('--token-file',type=Path,default=ROOT/'data/access-key')
    parser.add_argument('--connect-ip',help='Optional private IP override; TLS still verifies the URL hostname')
    args=parser.parse_args()
    text=(ROOT/'config/agent-instructions.md').read_text()
    targets = {
        args.codex_home / 'AGENTS.md': lambda old: replace_block(old, instructions(text)),
        args.codex_home / 'config.toml': lambda old: config(
            old, ROOT / 'data/workbench.db', args.url, args.token_file, args.connect_ip
        ),
    }
    if args.router:
        targets[args.router]=lambda old:replace_block(old,instructions(text))
    planned=[]
    if args.check:
        return report_stale(targets)
    for path,transform in targets.items():
        old=path.read_text() if path.exists() else ''
        new=transform(old)
        if new!=old:
            planned.append((path,new))
    for path,new in planned:
        print(('Update' if args.apply else 'Would update')+': '+str(path))
    if args.apply:
        stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        for path,new in planned:
            path.parent.mkdir(parents=True,exist_ok=True)
            if path.exists():
                shutil.copy2(path,path.with_name(path.name+'.before-workbench-'+stamp))
            target=path.resolve() if path.is_symlink() else path
            temporary=target.with_name(target.name+'.workbench-tmp')
            temporary.write_text(new)
            if target.exists():
                shutil.copymode(target,temporary)
            else:
                temporary.chmod(0o600 if target.name=='config.toml' else 0o644)
            temporary.replace(target)
        print(
            'Installed. Restart Codex to load the new MCP configuration. Workbench remains on the selected backend; '
            'this does not start a server or deploy anything.'
        )
    else:
        print('Preview only. Use --apply to install. No settings or shared instructions were changed.')
    return 0

if __name__=='__main__':
    sys.exit(main())
