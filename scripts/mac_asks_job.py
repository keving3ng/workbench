import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

LABEL = 'dev.kgeng.workbench-asks'
PLIST = Path(f'~/Library/LaunchAgents/{LABEL}.plist').expanduser()
LOG = Path('~/Library/Logs/workbench-asks.log').expanduser()
CODE_COPY = Path('~/Library/Application Support/workbench-asks').expanduser()
SLEEP_STATE = CODE_COPY.with_name('workbench-tool-times')
ROOT = Path(__file__).resolve().parents[1]
WORKBENCH_URL = 'https://workbench.keglab.dev'
AGENT = 'claude-mac'
RUN_AT = {'Hour': 20, 'Minute': 15}
LAUNCHCTL_SECONDS = 60
USAGE = 'usage: python3 -m scripts.mac_asks_job print|install|remove'


def job_definition() -> dict:
    return {
        'Label': LABEL,
        'ProgramArguments': [sys.executable, '-m', 'scripts.mac_daily'],
        'WorkingDirectory': str(CODE_COPY),
        'EnvironmentVariables': {'WORKBENCH_URL': WORKBENCH_URL, 'WORKBENCH_AGENT': AGENT},
        'StartCalendarInterval': RUN_AT,
        'RunAtLoad': True,
        'StandardOutPath': str(LOG),
        'StandardErrorPath': str(LOG),
    }


def launchctl(*arguments: str) -> bool:
    done = subprocess.run(['launchctl', *arguments], check=False, capture_output=True, timeout=LAUNCHCTL_SECONDS)
    return done.returncode == 0


def remove() -> None:
    launchctl('bootout', '--wait', f'gui/{os.getuid()}/{LABEL}')
    PLIST.unlink(missing_ok=True)
    LOG.unlink(missing_ok=True)
    if CODE_COPY.exists():
        shutil.rmtree(CODE_COPY)


def uninstall() -> None:
    remove()
    if SLEEP_STATE.exists():
        shutil.rmtree(SLEEP_STATE)


def copy_code() -> None:
    for package in ('scripts', 'workbench'):
        shutil.copytree(ROOT / package, CODE_COPY / package, ignore=shutil.ignore_patterns('__pycache__', 'static'))


def install() -> None:
    if CODE_COPY.resolve() == ROOT:
        raise RuntimeError('run this from a checkout of the workbench repository')
    remove()
    copy_code()
    PLIST.write_bytes(plistlib.dumps(job_definition()))
    if not launchctl('bootstrap', f'gui/{os.getuid()}', str(PLIST)):
        raise RuntimeError(f'launchctl did not load {PLIST}')


def main() -> None:
    actions = {'install': install, 'remove': uninstall,
               'print': lambda: print(plistlib.dumps(job_definition()).decode())}
    wanted = ' '.join(sys.argv[1:])
    if wanted not in actions:
        sys.exit(USAGE)
    actions[wanted]()


if __name__ == '__main__':
    main()
