#!/usr/bin/env python3
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

RAN_LINE = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)


def run_module(folder: Path, module_name: str, options: list[str]) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-m", "unittest", "discover", "-s", str(folder), "-p", module_name, *options]
    return subprocess.run(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", check=False)


def main(folder: Path, options: list[str]) -> int:
    files = sorted(folder.rglob("test*.py"), key=lambda file: file.stat().st_size, reverse=True)
    names = list(dict.fromkeys(file.name for file in files))
    total = 0
    failed = []
    with ThreadPoolExecutor(max_workers=os.cpu_count()) as pool:
        runs = {pool.submit(run_module, folder, name, options): name for name in names}
        for run in as_completed(runs):
            done = run.result()
            ran = RAN_LINE.search(done.stdout)
            sys.stdout.write(done.stdout)
            total += int(ran.group(1)) if ran else 0
            if ran is None or int(ran.group(1)) == 0 or done.returncode != 0:
                failed.append(runs[run])
    print(f"\nRan {total} tests from {len(names)} modules")
    if failed or total == 0:
        print(f"FAILED modules: {', '.join(sorted(failed)) or 'none ran a test'}")
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), sys.argv[2:]))
