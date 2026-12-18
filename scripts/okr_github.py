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
# BENCH-210: approved rule (Kevin, Dec 18). Only these count against the runner success rate.
RUNNER_LOST_MARKERS = ("lost communication with the server", "received a shutdown signal",
                       "was not acquired by runner")
SETUP_STEP = "Set up job"
FAILED_CONCLUSIONS = ("failure", "timed_out", "startup_failure")
RUNNER_FAILURE_RULE = (
    "A job counts as a runner failure only if GitHub loses the runner (runner lost communication, "
    "shut down mid-job or was never acquired) or the job dies during runner setup (its 'Set up job' "
    "step did not succeed). Every other failure is a code failure and is left out. "
    "Rate = succeeded / (succeeded + runner failures), jonas-label jobs, by UTC day the job finished. "
    "Cancelled and skipped jobs are not counted."
)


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


def annotations_for(repo: str, job_id: int) -> list[str] | None:
    """Messages GitHub attached to a job; None when the token cannot read check-run annotations."""
    try:
        pages = gh_json(f"repos/keving3ng/{repo}/check-runs/{job_id}/annotations?per_page=100")
    except subprocess.CalledProcessError:
        return None
    return [item.get("message") or "" for page in pages for item in page]


def runner_outcome(job: dict, messages: list[str]) -> str | None:
    """Classify a finished jonas job: 'ok', 'runner' failure, 'code' failure, or None (not counted)."""
    conclusion = job.get("conclusion")
    if conclusion == "success":
        return "ok"
    if conclusion not in (*FAILED_CONCLUSIONS, "cancelled"):
        return None
    if any(marker in message.lower() for message in messages for marker in RUNNER_LOST_MARKERS):
        return "runner"
    if conclusion == "cancelled":
        return None
    setup = next((step for step in job.get("steps") or [] if step.get("name") == SETUP_STEP), None)
    return "code" if setup and setup.get("conclusion") == "success" else "runner"


def add_runner_outcome(repo: str, job: dict, days: dict[str, dict]) -> None:
    if JONAS_LABEL not in job.get("labels", []) or not job.get("completed_at"):
        return
    needs_messages = job.get("conclusion") in (*FAILED_CONCLUSIONS, "cancelled")
    messages = annotations_for(repo, job["id"]) if needs_messages else []
    outcome = runner_outcome(job, messages or [])
    if outcome:
        day = days.setdefault(job["completed_at"][:10], {"ok": 0, "runner": 0, "code": 0, "unchecked": 0})
        day[outcome] += 1
        day["unchecked"] += messages is None and outcome == "code"


def runner_success_by_day(days: dict[str, dict]) -> list[dict]:
    rows = []
    for day, counts in sorted(days.items()):
        counted = counts["ok"] + counts["runner"]
        rows.append({
            "day": day,
            "rate_pct": round(100 * counts["ok"] / counted, 1) if counted else None,
            "succeeded": counts["ok"],
            "runner_failures": counts["runner"],
            "code_failures_excluded": counts["code"],
            # Code failures whose annotations could not be read, so a lost runner could not be ruled out.
            "code_failures_unchecked": counts["unchecked"],
        })
    return rows


def add_minutes_by_day(job: dict, days: dict[str, dict]) -> None:
    """BENCH-211: job minutes per UTC day the job finished, split jonas / GitHub-hosted / other self-hosted."""
    started, completed = job.get("started_at"), job.get("completed_at")
    if not started or not completed:
        return
    labels = job.get("labels", [])
    kind = "jonas" if JONAS_LABEL in labels else "other_self_hosted" if "self-hosted" in labels else "github_hosted"
    day = days.setdefault(completed[:10], {"jonas": 0.0, "github_hosted": 0.0, "other_self_hosted": 0.0})
    day[kind] += (parse(completed) - parse(started)).total_seconds() / 60


def jonas_share_by_day(days: dict[str, dict], today: datetime) -> list[dict]:
    """One entry per UTC day for the last WINDOW_DAYS days, oldest first; today is partial."""
    rows = []
    for back in range(WINDOW_DAYS - 1, -1, -1):
        day = (today - timedelta(days=back)).strftime("%Y-%m-%d")
        minutes = days.get(day, {"jonas": 0.0, "github_hosted": 0.0, "other_self_hosted": 0.0})
        total = sum(minutes.values())
        rows.append({
            "day": day,
            "share_pct": round(100 * minutes["jonas"] / total, 1) if total else None,
            "jonas_minutes": round(minutes["jonas"], 1),
            "github_hosted_minutes": round(minutes["github_hosted"], 1),
            "other_self_hosted_minutes": round(minutes["other_self_hosted"], 1),
        })
    return rows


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


GREEN_CONCLUSIONS = ("success", "skipped", "neutral")
CI_PER_PR_RULE = (
    "Per pull request: from the first push (the first pull_request workflow run created for the PR) to the "
    "moment every workflow run on one head commit had finished green (success, skipped or neutral; a re-run "
    "that passes counts when it finishes). PRs that never went green are left out. Day = UTC day the PR "
    "went green. Only runs created in the window are seen, so a PR first pushed before it counts from its "
    "first run inside the window."
)


def add_pr_run(repo: str, run: dict, prs: dict[str, dict]) -> None:
    """BENCH-214: group pull_request runs by PR, then by head commit."""
    numbers = [pr.get("number") for pr in run.get("pull_requests") or []]
    key = f"{repo}#{numbers[0]}" if numbers else f"{repo}@{run.get('head_branch')}"
    heads = prs.setdefault(key, {})
    head = heads.setdefault(run["head_sha"], {"first": run["created_at"], "last": run["updated_at"], "ok": True})
    head["first"] = min(head["first"], run["created_at"])
    head["last"] = max(head["last"], run["updated_at"])
    head["ok"] = head["ok"] and run.get("status") in (None, "completed") and run.get("conclusion") in GREEN_CONCLUSIONS


def push_to_green(heads: dict[str, dict]) -> tuple[str, float] | None:
    """(UTC day it went green, minutes from first push to the first all-green head commit), or None."""
    green = [head["last"] for head in heads.values() if head["ok"]]
    if not green:
        return None
    first_push, first_green = min(head["first"] for head in heads.values()), min(green)
    return first_green[:10], (parse(first_green) - parse(first_push)).total_seconds() / 60


def p90(values: list[float]) -> float:
    return statistics.quantiles(values, n=DECILES, method="inclusive")[8] if len(values) > 1 else values[0]


def ci_per_pr_by_day(prs: dict[str, dict], today: datetime) -> list[dict]:
    """One entry per UTC day for the last WINDOW_DAYS days, oldest first; today is partial."""
    by_day: dict[str, list[float]] = {}
    for heads in prs.values():
        result = push_to_green(heads)
        if result:
            by_day.setdefault(result[0], []).append(result[1])
    rows = []
    for back in range(WINDOW_DAYS - 1, -1, -1):
        day = (today - timedelta(days=back)).strftime("%Y-%m-%d")
        minutes = by_day.get(day, [])
        rows.append({
            "day": day,
            "median_minutes": round(statistics.median(minutes), 1) if minutes else None,
            "p90_minutes": round(p90(minutes), 1) if minutes else None,
            "prs": len(minutes),
        })
    return rows


def compute_snapshot() -> dict:
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%d")
    tally = {"pickups": [], "jonas_minutes": 0.0, "all_minutes": 0.0, "jobs": 0, "never_started": 0}
    prs: dict[str, dict] = {}
    runner_days: dict[str, dict] = {}
    minute_days: dict[str, dict] = {}
    for repo in REPOS:
        for run in runs_for(repo, since):
            for job in jobs_for(repo, run["id"]):
                add_job(job, tally)
                add_runner_outcome(repo, job, runner_days)
                add_minutes_by_day(job, minute_days)
            if run.get("event") == "pull_request":
                add_pr_run(repo, run, prs)
    pickups, jonas_minutes, all_minutes = tally["pickups"], tally["jonas_minutes"], tally["all_minutes"]
    ci_minutes = [result[1] for result in map(push_to_green, prs.values()) if result]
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
        "jonas_minutes_share_by_day": jonas_share_by_day(minute_days, now),
        "ci_minutes_per_pr_median": round(statistics.median(ci_minutes), 1) if ci_minutes else None,
        "ci_minutes_per_pr_p90": round(p90(ci_minutes), 1) if ci_minutes else None,
        "ci_minutes_per_pr_sample": len(ci_minutes),
        "ci_per_pr_by_day": ci_per_pr_by_day(prs, now),
        "ci_per_pr_rule": CI_PER_PR_RULE,
        "runner_success_by_day": runner_success_by_day(runner_days),
        "runner_failure_rule": RUNNER_FAILURE_RULE,
    }


def main() -> None:
    text = json.dumps(compute_snapshot(), indent=2) + "\n"
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
