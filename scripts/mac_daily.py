import subprocess
import sys

JOBS = ('scripts.mac_asks', 'scripts.mac_spend', 'scripts.mac_ticket_usage', 'scripts.mac_tool_times')
JOB_SECONDS = 3600


def succeeded(module: str) -> bool:
    try:
        return subprocess.run([sys.executable, '-m', module], check=False, timeout=JOB_SECONDS).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def main() -> None:
    failed = []
    for module in JOBS:
        if not succeeded(module):
            failed.append(module)
    if failed:
        sys.exit(f'failed: {", ".join(failed)}')


if __name__ == '__main__':
    main()
