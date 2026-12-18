import json
import statistics
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPOS = ["partiful-api", "jonas-config", "kwant", "keg-discord", "vivisualizer", "keg-watch",
         "vivoot", "tv-but-better", "kegrun", "icloud-mover", "botkit", "bots"]
JONAS_LABEL = "jonas"
WINDOW_DAYS = 7
DECILES = 10


# Refresh the OKR snapshot: python3 scripts/okr_github.py workbench/static/okr.json
def gh_json(path: str) -> object:
    out = subprocess.run(["gh", "api", "--paginate", path], capture_output=True, text=True, check=True)
    if not out.stdout.startswith(("[", "{")):
        return out.stdout
    return json.loads("[" + out.stdout.replace("][", ",") + "]")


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


def add_job(job: dict, tally: dict) -> None:
    tally["jobs"] += 1
    labels = job.get("labels", [])
    started = job.get("started_at")
    completed = job.get("completed_at")
    if not started or not completed:
        if JONAS_LABEL in labels:
            tally["never_started"] += 1
        return
    minutes = (parse(completed) - parse(started)).total_seconds() / 60
    tally["all_minutes"] += minutes
    if JONAS_LABEL in labels:
        tally["jonas_minutes"] += minutes
        tally["pickups"].append((parse(started) - parse(job.get("created_at"))).total_seconds())


def add_pr_run(repo: str, run: dict, ci_per_sha: dict[str, dict]) -> None:
    first = {"first": run["created_at"], "last": run["updated_at"], "ok": True}
    entry = ci_per_sha.setdefault(f"{repo}@{run['head_sha']}", first)
    entry["first"] = min(entry["first"], run["created_at"])
    entry["last"] = max(entry["last"], run["updated_at"])
    entry["ok"] = entry["ok"] and run.get("conclusion") == "success"


def compute_snapshot() -> dict:
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%d")
    tally = {"pickups": [], "jonas_minutes": 0.0, "all_minutes": 0.0, "jobs": 0, "never_started": 0}
    ci_per_sha: dict[str, dict] = {}
    for repo in REPOS:
        for run in runs_for(repo, since):
            for job in jobs_for(repo, run["id"]):
                add_job(job, tally)
            if run.get("event") == "pull_request":
                add_pr_run(repo, run, ci_per_sha)
    pickups, jonas_minutes, all_minutes = tally["pickups"], tally["jonas_minutes"], tally["all_minutes"]
    ci_minutes = [
        (parse(v["last"]) - parse(v["first"])).total_seconds() / 60
        for v in ci_per_sha.values() if v["ok"]
    ]
    return {
        "generated_at": now.isoformat(),
        "window_days": WINDOW_DAYS,
        "repos": len(REPOS),
        "jobs_seen": tally["jobs"],
        "jonas_jobs_never_started": tally["never_started"],
        "pickup_seconds_p50": statistics.median(pickups) if pickups else None,
        "pickup_seconds_p90": statistics.quantiles(pickups, n=DECILES)[8] if len(pickups) >= DECILES else None,
        "pickup_sample": len(pickups),
        "jonas_minutes_share_pct": round(100 * jonas_minutes / all_minutes, 1) if all_minutes else None,
        "ci_minutes_per_pr_median": round(statistics.median(ci_minutes), 1) if ci_minutes else None,
        "ci_minutes_per_pr_sample": len(ci_minutes),
    }


def main() -> None:
    text = json.dumps(compute_snapshot(), indent=2) + "\n"
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
