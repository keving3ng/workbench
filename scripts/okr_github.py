import json
import statistics
import sys
from pathlib import Path
import subprocess
from datetime import datetime, timedelta, timezone

REPOS = ["partiful-api", "jonas-config", "kwant", "keg-discord", "vivisualizer", "keg-watch",
         "vivoot", "tv-but-better", "kegrun", "icloud-mover", "botkit", "bots"]
JONAS_LABEL = "jonas"
WINDOW_DAYS = 7


# Refresh the OKR snapshot: python3 scripts/okr_github.py workbench/static/okr.json
def gh_json(path: str) -> object:
    out = subprocess.run(["gh", "api", "--paginate", path], capture_output=True, text=True, check=True)
    return json.loads("[" + out.stdout.replace("][", ",") + "]") if out.stdout.startswith("[") or out.stdout.startswith("{") else out.stdout


def parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def runs_for(repo: str, since: str) -> list[dict]:
    data = gh_json(f"repos/keving3ng/{repo}/actions/runs?created=>={since}&per_page=100")
    runs: list[dict] = []
    for page in data:
        runs.extend(page.get("workflow_runs", []))
    return runs


def jobs_for(repo: str, run_id: int) -> list[dict]:
    data = gh_json(f"repos/keving3ng/{repo}/actions/runs/{run_id}/jobs?per_page=100")
    jobs: list[dict] = []
    for page in data:
        jobs.extend(page.get("jobs", []))
    return jobs


def compute_snapshot() -> dict:
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%d")
    pickups: list[float] = []
    jonas_minutes = 0.0
    all_minutes = 0.0
    ci_per_sha: dict[str, dict] = {}
    job_count = 0
    never_started = 0
    for repo in REPOS:
        for run in runs_for(repo, since):
            for job in jobs_for(repo, run["id"]):
                job_count += 1
                labels = job.get("labels", [])
                created = job.get("created_at")
                started = job.get("started_at")
                completed = job.get("completed_at")
                if not started or not completed:
                    if JONAS_LABEL in labels:
                        never_started += 1
                    continue
                minutes = (parse(completed) - parse(started)).total_seconds() / 60
                all_minutes += minutes
                if JONAS_LABEL in labels:
                    jonas_minutes += minutes
                    pickups.append((parse(started) - parse(created)).total_seconds())
            if run.get("event") == "pull_request":
                sha = run["head_sha"]
                entry = ci_per_sha.setdefault(f"{repo}@{sha}", {"first": run["created_at"], "last": run["updated_at"], "ok": True})
                entry["first"] = min(entry["first"], run["created_at"])
                entry["last"] = max(entry["last"], run["updated_at"])
                entry["ok"] = entry["ok"] and run.get("conclusion") == "success"
    ci_minutes = [
        (parse(v["last"]) - parse(v["first"])).total_seconds() / 60
        for v in ci_per_sha.values() if v["ok"]
    ]
    result = {
        "generated_at": now.isoformat(),
        "window_days": WINDOW_DAYS,
        "repos": len(REPOS),
        "jobs_seen": job_count,
        "jonas_jobs_never_started": never_started,
        "pickup_seconds_p50": statistics.median(pickups) if pickups else None,
        "pickup_seconds_p90": statistics.quantiles(pickups, n=10)[8] if len(pickups) >= 10 else None,
        "pickup_sample": len(pickups),
        "jonas_minutes_share_pct": round(100 * jonas_minutes / all_minutes, 1) if all_minutes else None,
        "ci_minutes_per_pr_median": round(statistics.median(ci_minutes), 1) if ci_minutes else None,
        "ci_minutes_per_pr_sample": len(ci_minutes),
    }
    return result


def main() -> None:
    text = json.dumps(compute_snapshot(), indent=2) + "\n"
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
