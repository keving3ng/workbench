import os
import plistlib
import subprocess
import sys
from pathlib import Path

LABEL = 'dev.kgeng.workbench-asks'
PLIST = Path(f'~/Library/LaunchAgents/{LABEL}.plist').expanduser()
LOG = Path('~/Library/Logs/workbench-asks.log').expanduser()
ROOT = Path(__file__).resolve().parents[1]
WORKBENCH_URL = 'https://workbench.keglab.dev'
AGENT = 'claude-mac'
RUN_AT = {'Hour': 20, 'Minute': 15}
USAGE = 'usage: python3 -m scripts.mac_asks_job print|install|remove'


def job_definition() -> dict:
    return {
        'Label': LABEL,
        'ProgramArguments': [sys.executable, '-m', 'scripts.mac_asks'],
        'WorkingDirectory': str(ROOT),
        'EnvironmentVariables': {'WORKBENCH_URL': WORKBENCH_URL, 'WORKBENCH_AGENT': AGENT},
        'StartCalendarInterval': RUN_AT,
        'RunAtLoad': True,
        'StandardOutPath': str(LOG),
        'StandardErrorPath': str(LOG),
    }


def launchctl(*arguments: str, must_work: bool) -> None:
    subprocess.run(['launchctl', *arguments], check=must_work, capture_output=not must_work)


def remove() -> None:
    launchctl('bootout', f'gui/{os.getuid()}/{LABEL}', must_work=False)
    PLIST.unlink(missing_ok=True)


def install() -> None:
    remove()
    PLIST.write_bytes(plistlib.dumps(job_definition()))
    launchctl('bootstrap', f'gui/{os.getuid()}', str(PLIST), must_work=True)


def main() -> None:
    actions = {'print': lambda: print(plistlib.dumps(job_definition()).decode()), 'install': install, 'remove': remove}
    wanted = ' '.join(sys.argv[1:])
    if wanted not in actions:
        sys.exit(USAGE)
    actions[wanted]()


if __name__ == '__main__':
    main()
