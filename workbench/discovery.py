"""Local repository discovery and idempotent Keg migration ticket preparation.

Reads source metadata only; never runs project scripts or deployment commands.
"""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

MAX_EVIDENCE_DEPTH = 4
MAX_SCAN_DEPTH = 6
MAX_SLUG_LENGTH = 16
MIN_SLUG_LENGTH = 2

SKIP = {'.git','node_modules','.venv','venv','env','.next','dist','build','vendor','__pycache__',
        '.cache','.planning','.astro','.codex','.claude','.agents','coverage','.svelte-kit',
        '.wrangler','target','Pods','local','data','keys','.tools','.obsidian','.vercel',
        'playwright-report','test-results','.turbo','.yarn','.pnpm-store','logs','backups'}
CONFIG = {'package.json','pyproject.toml','requirements.txt','Cargo.toml','go.mod','pom.xml',
          'Dockerfile','compose.yaml','compose.yml','docker-compose.yml','docker-compose.yaml'}
SOURCE = {'.py','.js','.jsx','.ts','.tsx','.html','.go','.rs','.java','.kt','.swift','.mc'}
CONFIG_ENV = 'WORKBENCH_DISCOVERY_CONFIG'
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / 'data' / 'discovery-config.json'
EMPTY_CONFIG = {'keys':{},'active':[],'also_current':[],'non_service':[],'archived':[],'legacy_prefixes':[],
                'non_service_prefixes':[],'key_prefix_aliases':{},'strategy_overrides':{},
                'display_names':{},'verify_existing':[],'contract':'','runbook':''}


def load_config(path: str | Path | None = None) -> dict:
    """Read the private, git-ignored discovery config; a missing file means no special cases.

    Path precedence: argument, then WORKBENCH_DISCOVERY_CONFIG, then data/discovery-config.json.
    See docs/discovery-config.example.json for the shape.
    """
    chosen=Path(path or os.environ.get(CONFIG_ENV) or DEFAULT_CONFIG_PATH)
    config={key:(type(value)() if not isinstance(value,str) else value) for key,value in EMPTY_CONFIG.items()}
    if not chosen.is_file():
        return config
    loaded=json.loads(chosen.read_text())
    unknown=set(loaded)-set(EMPTY_CONFIG)
    if unknown:
        raise ValueError('Unknown discovery config keys: '+', '.join(sorted(unknown)))
    config.update(loaded)
    return config


def git(path: Path, *args: str) -> str:
    result=subprocess.run(['git','-C',str(path),*args],capture_output=True,text=True,check=False,timeout=10)
    return result.stdout.strip() if result.returncode==0 else ''


def remote_url(path: Path) -> str:
    value=git(path,'remote','get-url','origin')
    if '://' in value:
        authority=value.split('://',1)[1].split('/',1)[0]
        if '@' in authority:
            return ''
    if any(c in value for c in '\r\n') or re.search(r'(token|password|secret)=',value,re.I):
        return ''
    return value


def key_for(relative: str, config: dict) -> str:
    if relative in config['keys']:
        return config['keys'][relative]
    value=relative
    for prefix,replacement in config['key_prefix_aliases'].items():
        value=value.replace(prefix,replacement)
    value=re.sub('[^a-z0-9_]','_',value.lower()).strip('_')
    if not value or not value[0].isalpha():
        value='p_'+value
    return (
        value
        if MIN_SLUG_LENGTH <= len(value) <= MAX_SLUG_LENGTH
        else value[:11] + '_' + hashlib.sha256(relative.encode()).hexdigest()[:4]
    )


def source_at(path: Path) -> bool:
    names={p.name for p in path.iterdir() if p.is_file()}
    return bool(names&CONFIG or any(Path(name).suffix in SOURCE for name in names) or
                ('README.md' in names and (path/'src').is_dir()))


def evidence(path: Path, repository_roots: set[Path]) -> list[str]:
    files=[]
    for current,dirs,names in os.walk(path,followlinks=False):
        current=Path(current)
        depth=len(current.relative_to(path).parts)
        dirs[:]=sorted(d for d in dirs if d not in SKIP and not d.startswith('.') and depth<MAX_EVIDENCE_DEPTH and
                       not (current/d).is_symlink() and (current/d) not in repository_roots)
        for name in sorted(names):
            rel=(current/name).relative_to(path)
            if (
                name in CONFIG
                or name == 'keg.json'
                or name.startswith('Dockerfile')
                or name.startswith('wrangler.')
                or name in ('netlify.toml', 'vercel.json', 'fly.toml')
            ):
                files.append(str(rel))
        # GitHub workflows are useful deployment evidence, without reading secrets or values.
    workflows=path/'.github/workflows'
    if workflows.is_dir():
        files.extend(
            str(p.relative_to(path))
            for p in sorted(workflows.iterdir())
            if p.suffix in ('.yml', '.yaml') and p.is_file()
        )
    return sorted(set(files))


def _scan_dirs(path: Path, dirs: list[str], depth: int, max_depth: int, git_roots: set | None = None) -> list[str]:
    return sorted(
        d
        for d in dirs
        if d not in SKIP
        and not d.startswith('.')
        and depth < max_depth
        and not (path / d).is_symlink()
        and (git_roots is None or (path / d) not in git_roots)
    )


def _find_git_roots(root: Path) -> set[Path]:
    found = set()
    for current,dirs,_names in os.walk(root,followlinks=False):
        path=Path(current)
        depth=len(path.relative_to(root).parts)
        dirs[:] = _scan_dirs(path, dirs, depth, MAX_SCAN_DEPTH)
        if depth and (path/'.git').exists():
            found.add(path)
    return found


def _find_nongit_projects(root: Path, git_roots: set[Path]) -> set[Path]:
    # Nongit projects are included only outside an existing repository; nested packages stay with their repository.
    found = set()
    for current,dirs,_names in os.walk(root,followlinks=False):
        path=Path(current)
        depth=len(path.relative_to(root).parts)
        dirs[:] = _scan_dirs(path, dirs, depth, MAX_EVIDENCE_DEPTH, git_roots)
        if depth and not any(parent in git_roots for parent in (path,*path.parents)) and source_at(path):
            found.add(path)
            dirs[:]=[]
    return found


def _package_descriptions(path: Path, files: list[str]) -> list[str]:
    # Extract descriptions, never scripts, dependencies or environment/config values.
    metadata=[]
    for name in [f for f in files if Path(f).name=='package.json'][:8]:
        try:
            package=json.loads((path/name).read_text())
            description=package.get('description','')
            if (
                isinstance(description, str)
                and description
                and not re.search(r'(token|password|secret|api.key)', description, re.I)
            ):
                metadata.append(description[:200])
        except (ValueError,OSError):
            pass
    return metadata


def _strategy_for(rel: str, config: dict, files: list[str], root_text: str) -> str:
    cloud = bool(
        any(Path(f).name.startswith('wrangler.') for f in files)
        or re.search(r'Cloudflare Pages|Cloudflare Workers|cloudflare pages', root_text)
    )
    container=any('Dockerfile' in Path(f).name or 'compose' in Path(f).name for f in files)
    library = rel in config['non_service'] or (
        rel.startswith(tuple(config['non_service_prefixes'])) and not container
    )
    if rel in config['strategy_overrides']:
        return config['strategy_overrides'][rel]
    if library:
        return 'non-service'
    if cloud:
        return 'external-host'
    if container:
        return 'container'
    return 'application-assessment'


def _phase_for(rel: str, config: dict) -> str:
    if rel.startswith(tuple(config['legacy_prefixes'])):
        return 'legacy'
    if rel in config['archived']:
        return 'archived'
    if rel in config['active'] or rel in config['also_current']:
        return 'current'
    return 'prototype-or-unconfirmed'


def _project_record(root: Path, paths: list[Path], git_roots: set[Path], config: dict) -> dict:
    # The main checkout normally owns its .git directory; linked worktrees use a .git file.
    path=sorted(paths,key=lambda p:(not (p/'.git').is_dir(),len(p.parts),str(p)))[0]
    rel=str(path.relative_to(root))
    files=evidence(path,git_roots-{path})
    instructions=[name for name in ('AGENTS.md','CLAUDE.md','README.md') if (path/name).is_file()]
    metadata=_package_descriptions(path, files)
    root_text=''
    for name in instructions:
        root_text+=(path/name).read_text(errors='replace')[:12000]+'\n'
    strategy=_strategy_for(rel, config, files, root_text)
    phase=_phase_for(rel, config)
    name=rel if '/' in rel else config['display_names'].get(rel,path.name)
    return {
        'key': key_for(rel, config),
        'name': name,
        'relative_path': rel,
        'path': str(path),
        'repo_url': remote_url(path) if path in git_roots else '',
        'strategy': strategy,
        'phase': phase,
        'evidence': files,
        'instructions': instructions,
        'description': (
            ' / '.join(metadata)[:350]
            if metadata
            else f'{name}: {strategy.replace("-", " ")}; {phase.replace("-", " ")}.'
        )[:1000],
        'related_checkouts': [str(p) for p in paths if p != path],
    }


def _group_checkouts(candidates: set[Path], git_roots: set[Path]) -> list[list[Path]]:
    groups={}
    for path in sorted(candidates):
        common=git(path,'rev-parse','--git-common-dir') if path in git_roots else ''
        identity=str((path/common).resolve()) if common else str(path)
        groups.setdefault(identity,[]).append(path)
    return list(groups.values())


def _excluded_roots(root: Path, results: list[dict], aliases: list[dict]) -> list[dict]:
    covered={Path(p['path']).relative_to(root).parts[0] for p in results}|{Path(a['path']).parts[0] for a in aliases}
    excluded=[]
    for path in sorted(root.iterdir()):
        if not path.is_dir() or path.name.startswith('.') or path.name in covered:
            continue
        reason = (
            'No independent source project; workspace metadata, runtime data, empty folder, or container for '
            'separately discovered repositories.'
        )
        excluded.append({'path':path.name,'reason':reason})
    return excluded


def discover(root: str | Path, config: dict | None = None) -> dict:
    config=config or load_config()
    root=Path(root).resolve()
    git_roots=_find_git_roots(root)
    candidates=git_roots|_find_nongit_projects(root, git_roots)
    results=[]
    aliases=[]
    for paths in _group_checkouts(candidates, git_roots):
        record=_project_record(root, paths, git_roots, config)
        canonical=Path(record['path'])
        for alias in paths:
            if alias!=canonical:
                aliases.append({
                    'path':str(alias.relative_to(root)),
                    'canonical':record['relative_path'],
                    'reason':'linked Git worktree',
                })
        results.append(record)
    results.sort(key=lambda p:p['relative_path'])
    return {
        'root':str(root),
        'projects':results,
        'aliases':aliases,
        'excluded_roots':_excluded_roots(root, results, aliases),
    }


def migration_task(project: dict, config: dict | None = None) -> dict:
    config=config or load_config()
    rel=project['relative_path']
    strategy=project['strategy']
    verify=rel in config['verify_existing']
    title=('Verify and complete the Keg deployment migration' if verify else
           'Adopt Keg for infrastructure-managed service migrations' if strategy=='infrastructure' else
           'Define the Keg deployment boundary and migrate applicable delivery' if strategy=='non-service' else
           'Migrate deployment workflow to Keg')+' · '+project['name']
    paths=', '.join('`'+p+'`' for p in project['evidence'][:35]) or 'No deployment descriptor found in source metadata.'
    notes = {
        'container': (
            'Inspect the current container/Compose and CI ownership. Identify application ports, health checks, '
            'persistent paths, secrets by name, and dependencies. Keg supports one HTTP container and optional /data '
            'volume. Preserve and back up existing data before any adoption; do not point a new empty volume at a '
            'stateful service and call it migrated.'
        ),
        'external-host': (
            'The source indicates an existing external/Cloudflare deployment. Preserve its public hostname, edge '
            'features, storage, and publishing behavior. Do not move it to the NAS merely to fit Keg. Determine which '
            'delivery responsibilities Keg should coordinate; if the current profile cannot represent them, publish a '
            'migration proposal and file the required infra capability request before a cutover.'
        ),
        'non-service': (
            'This is a library, CLI, device tool, configuration/documentation repository, or practice/spec project '
            'without an established standalone HTTP service. Identify any real deployable component or release '
            'workflow first. Migrate applicable consumers/docs to the Keg contract. If there is no deployment to '
            'migrate, attach a short document explaining that boundary and mark the ticket complete with evidence; do '
            'not manufacture a server or deploy archived/client materials.'
        ),
        'infrastructure': (
            'Keg itself is already implemented. Inventory services and legacy ownership, bring the deployment '
            'runbooks/router/templates into agreement with the contract, and onboard supported services incrementally. '
            'Keep the privileged control plane on its own documented install/upgrade path. Unsupported managed '
            'profiles require infrastructure design work; never adopt Unraid or legacy containers by force.'
        ),
        'device-and-web': (
            'Keep Garmin Connect IQ build/install/signing on the device workflow. Assess the browser designer '
            'separately for optional Keg hosting. Do not upload signing keys, device artifacts, or local runtime data '
            'in a web build context. Document the device/web boundary and migrate only the hosting component that is '
            'actually applicable.'
        ),
        'application-assessment': (
            'Inspect the actual entry point, build and current hosting before choosing a profile. If this is a '
            'deployable HTTP app, define a health endpoint and minimal build allowlist, then onboard it through Keg. '
            'If it is a prototype or lacks a deployable runtime, publish a short applicability/migration plan before '
            'creating infrastructure.'
        ),
    }[strategy]
    if rel=='workbench':
        notes += (
            ' For Workbench use only Dockerfile, workbench/, and scripts/backup.py as build inputs; container 8402, '
            '/readyz, /data UID/GID 1000. Preserve the existing local project/task/document database through a '
            'verified SQLite backup and a Keg-owned data migration before onboarding. Register infra and configure Keg '
            '→ Workbench delivery through the administrator integration endpoint, without recording the access key in '
            'tickets.'
        )
    if verify:
        notes += (
            ' This repo already has keg.json and Keg owns the running container according to current source '
            'documentation. Reconcile live context/releases and finish missing documentation or provenance only; do '
            'not re-adopt it with Compose or repeat a successful deployment just to satisfy this ticket.'
        )
    if project['phase'] in ('legacy','archived'):
        notes += (
            ' This project is legacy/archived. Confirm its current ownership and whether it should be revived; '
            'otherwise record a no-cutover decision. Do not publish client code, fixtures, or credentials to personal '
            'infrastructure.'
        )
    reference = ''.join(
        f'{label}: {value}\n'
        for label, value in (('Contract', config['contract']), ('Keg implementation/runbook', config['runbook']))
        if value
    )
    description = f'''Source checkout: {project['path']}
Project classification: {project['strategy']}; {project['phase']}.
Read root instructions: {', '.join(project['instructions']) or 'none found; inspect repository conventions'}.
{reference}Discovery evidence (paths only): {paths}

{notes}

For supported deployments, keep only local preparation and an explicit build allowlist in keg.json. Read keg context \
and keg inspect before acting. Keg owns host ports, networking, credentials, routes, config revisions, builds, jobs \
and releases. Set WORKBENCH_TASK_ID to this ticket and a unique KEG_AGENT. Keep renewing the Workbench claim while \
awaiting jobs; on lost ownership stop initiating new work and reconcile durable Keg job IDs before retrying.

If Keg queues an infrastructure request, poll keg request-status until it returns the infra Workbench task ID. The \
owning worker must link that dependency with its own claim token and current version, leave a handoff, and mark the \
application task blocked. Completion of the infra ticket requires a fresh configuration read before retrying. Never \
include credentials, raw environment dumps, private runtime data, .git or dependency directories in ticket evidence \
or build uploads.'''
    acceptance = '''1. Current deployment/release mechanism, owners, data, dependencies, and Keg applicability are \
documented from current source and live context when accessible.
2. For a supported app: a minimal keg.json allowlist, correct container requirements, Keg registration/config, and \
updated runbook replace competing deployment ownership. Preserve existing data and retain a recovery path.
3. For external-host, device, library, archived or unsupported profiles: a reviewable document identifies the correct \
boundary; any required capability change is tracked in infra and linked before a cutover. No forced NAS migration or \
unrequested publishing.
4. A completed cutover records Keg job_id, release_id, immutable image, URL and health evidence. Otherwise the task \
records the explicit applicability/no-cutover decision or remains blocked on a documented dependency. Never report a \
proposed migration as deployed.
5. Handoff explains what changed, what remains, and validation performed; secrets and private data stay out of \
Workbench and build contexts.'''
    return {'project_id':project['key'],'title':title,'work_type':'planned','description':description,
            'acceptance':acceptance,'status':'ready' if rel in config['active'] else 'needs_spec','priority':2,
            'labels':['keg','deployment-migration','discovered',project['strategy'],project['phase']],
            'idempotency_key':'keg-contract-v1-migration:'+rel}
