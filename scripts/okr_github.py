import bisect
import http.client
import json
import os
import statistics
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from pathlib import Path

REPOS = ["partiful-api", "jonas-config", "kwant", "keg-discord", "vivisualizer", "keg-watch",
         "vivoot", "tv-but-better", "kegrun", "icloud-mover", "botkit", "bots"]
HOSTED_REPOS = ["workbench", "bullpen", "overpour", "vball-tracker", "open-volleyball-analysis",
                "boardroom", "kgeng.dev", "matchamap"]
JONAS_LABEL = "jonas"
WINDOW_DAYS = 7
DECILES = 10
RUNNER_LOST_MARKERS = ("lost communication with the server", "received a shutdown signal",
                       "was not acquired by runner")
SETUP_STEP = "Set up job"
NO_ACCESS = (403, 404)
FINISHED_JOBS: dict[tuple, list[dict]] = {}
FAILED_CONCLUSIONS = ("failure", "timed_out", "startup_failure")
RUNNER_FAILURE_RULE = (
    "A job counts as a runner failure only if GitHub loses the runner (runner lost communication, "
    "shut down mid-job or was never acquired) or the job dies during runner setup (its 'Set up job' "
    "step did not succeed or a step never finished). Every other failure is a code failure and is left out. "
    "Rate = succeeded / (succeeded + runner failures), jonas-label jobs, by UTC day the job finished. "
    "Cancelled and skipped jobs are not counted."
)


GITHUB_API = "https://api.github.com/"
TOKEN_ENV = "GITHUB_ACTIONS_READ_TOKEN"
PAGE_RETRIES = 2
FIRST_SERVER_ERROR = 500
TOO_MANY_REQUESTS = 429


def next_link(header: str | None) -> str | None:
    for part in (header or "").split(","):
        target, _, params = part.partition(";")
        if 'rel="next"' in params:
            return target.strip().strip("<>")
    return None


def read_page(request: urllib.request.Request) -> tuple[object, str | None]:
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read()), response.headers.get("Link")


def read_page_with_retries(request: urllib.request.Request) -> tuple[object, str | None]:
    for _ in range(PAGE_RETRIES):
        try:
            return read_page(request)
        except urllib.error.HTTPError as error:
            if error.code < FIRST_SERVER_ERROR:
                raise
        except (OSError, http.client.HTTPException):
            continue
    return read_page(request)


def api_request(url: str) -> urllib.request.Request:
    return urllib.request.Request(url, headers={
        "Authorization": f"Bearer {os.environ[TOKEN_ENV]}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    })


def read_one_run() -> None:
    read_page_with_retries(api_request(f"{GITHUB_API}repos/keving3ng/{REPOS[0]}/actions/runs?per_page=1"))


def http_json(path: str) -> list[dict]:
    url: str | None = GITHUB_API + path
    pages: list[dict] = []
    while url:
        page, link = read_page_with_retries(api_request(url))
        pages.append(page)
        url = next_link(link)
    return pages


def gh_json(path: str) -> object:
    if os.environ.get(TOKEN_ENV):
        return http_json(path)
    out = subprocess.run(["gh", "api", "--paginate", path], capture_output=True, text=True, check=True)
    if not out.stdout.startswith(("[", "{")):
        return out.stdout
    return json_pages(out.stdout.strip())


def json_pages(text: str) -> list:
    decoder = json.JSONDecoder()
    pages = []
    position = 0
    while position < len(text):
        page, end = decoder.raw_decode(text, position)
        pages.append(page)
        position = len(text) - len(text[end:].lstrip())
    return pages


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


def window_jobs(repo: str, since: str) -> list[tuple[dict, list[dict]]]:
    found = []
    for run in runs_for(repo, since):
        key = (repo, run["id"], run.get("updated_at"))
        jobs = FINISHED_JOBS.get(key)
        if jobs is None:
            jobs = jobs_for(repo, run["id"])
            if run.get("status") == "completed":
                FINISHED_JOBS[key] = jobs
        found.append((run, jobs))
    return found


def rate_limited(error: subprocess.CalledProcessError | urllib.error.HTTPError) -> bool:
    if isinstance(error, subprocess.CalledProcessError):
        return "rate limit" in (error.stderr or "").lower()
    headers = error.headers
    if error.code == TOO_MANY_REQUESTS or headers.get("x-ratelimit-remaining") == "0" or headers.get("retry-after"):
        return True
    return error.code in NO_ACCESS and b"rate limit" in error.read().lower()


def readable_runs(since: str) -> tuple[list[tuple[str, dict, list[dict]]], list[str]]:
    found = [(repo, run, jobs) for repo in REPOS for run, jobs in window_jobs(repo, since)]
    unreadable = []
    for repo in HOSTED_REPOS:
        try:
            found += [(repo, run, jobs) for run, jobs in window_jobs(repo, since)]
        except (subprocess.CalledProcessError, urllib.error.HTTPError) as error:
            if rate_limited(error) or getattr(error, "code", NO_ACCESS[0]) not in NO_ACCESS:
                raise
            unreadable.append(repo)
    return found, unreadable


def annotations_for(repo: str, job_id: int) -> list[str] | None:
    try:
        pages = gh_json(f"repos/keving3ng/{repo}/check-runs/{job_id}/annotations?per_page=100")
    except (subprocess.CalledProcessError, urllib.error.HTTPError) as error:
        if rate_limited(error):
            raise
        return None
    return [item.get("message") or "" for page in pages for item in page]


def runner_outcome(job: dict, messages: list[str]) -> str | None:
    conclusion = job.get("conclusion")
    if conclusion == "success":
        return "ok"
    if conclusion not in (*FAILED_CONCLUSIONS, "cancelled"):
        return None
    if any(marker in message.lower() for message in messages for marker in RUNNER_LOST_MARKERS):
        return "runner"
    if conclusion == "cancelled":
        return None
    if any(step.get("status", "completed") != "completed" for step in job.get("steps") or []):
        return "runner"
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
            "code_failures_unchecked": counts["unchecked"],
        })
    return rows


def add_minutes_by_day(job: dict, days: dict[str, dict]) -> None:
    started, completed = job.get("started_at"), job.get("completed_at")
    if not started or not completed or job.get("conclusion") == "skipped":
        return
    labels = job.get("labels", [])
    kind = "jonas" if JONAS_LABEL in labels else "other_self_hosted" if "self-hosted" in labels else "github_hosted"
    day = days.setdefault(completed[:10], {"jonas": 0.0, "github_hosted": 0.0, "other_self_hosted": 0.0})
    day[kind] += (parse(completed) - parse(started)).total_seconds() / 60


def missing_repos(unreadable: list[str]) -> dict:
    return {"unreadable_repos": len(unreadable)} if unreadable else {}


def jonas_share_by_day(days: dict[str, dict], today: datetime, unreadable: list[str]) -> list[dict]:
    rows = []
    for back in range(WINDOW_DAYS - 1, -1, -1):
        day = (today - timedelta(days=back)).strftime("%Y-%m-%d")
        minutes = days.get(day, {"jonas": 0.0, "github_hosted": 0.0, "other_self_hosted": 0.0})
        total = sum(minutes.values())
        rows.append({
            "day": day,
            "share_pct": round(100 * minutes["jonas"] / total, 1) if total and not unreadable else None,
            **missing_repos(unreadable),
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
    if JONAS_LABEL in labels:
        tally["pickups"].append((parse(started) - parse(job.get("created_at"))).total_seconds())
    if job.get("conclusion") == "skipped":
        return
    minutes = (parse(completed) - parse(started)).total_seconds() / 60
    tally["all_minutes"] += minutes
    if JONAS_LABEL in labels:
        tally["jonas_minutes"] += minutes


GREEN_CONCLUSIONS = ("success", "skipped", "neutral")
CI_PER_PR_RULE = (
    "Per pull request: from the first push (the first pull_request workflow run created for the PR) to the "
    "moment every workflow run on one head commit had finished green (success, skipped or neutral; a re-run "
    "that passes counts when it finishes). PRs that never went green are left out. Day = UTC day the PR "
    "went green. Only runs created in the window are seen, so a PR first pushed before it counts from its "
    "first run inside the window."
)


def add_pr_run(repo: str, run: dict, prs: dict[str, dict]) -> None:
    numbers = [pr.get("number") for pr in run.get("pull_requests") or []]
    key = f"{repo}#{numbers[0]}" if numbers else f"{repo}@{run.get('head_branch')}"
    heads = prs.setdefault(key, {})
    head = heads.setdefault(run["head_sha"], {"first": run["created_at"], "last": run["updated_at"], "ok": True})
    head["first"] = min(head["first"], run["created_at"])
    head["last"] = max(head["last"], run["updated_at"])
    head["ok"] = head["ok"] and run.get("status") in (None, "completed") and run.get("conclusion") in GREEN_CONCLUSIONS


def push_to_green(heads: dict[str, dict]) -> tuple[str, float] | None:
    green = [head["last"] for head in heads.values() if head["ok"]]
    if not green:
        return None
    first_push, first_green = min(head["first"] for head in heads.values()), min(green)
    return first_green[:10], (parse(first_green) - parse(first_push)).total_seconds() / 60


def p90(values: list[float]) -> float:
    return statistics.quantiles(values, n=DECILES, method="inclusive")[8] if len(values) > 1 else values[0]


def ci_per_pr_by_day(prs: dict[str, dict], today: datetime, unreadable: list[str]) -> list[dict]:
    by_day: dict[str, list[float]] = {}
    for heads in prs.values():
        result = push_to_green(heads)
        if result:
            by_day.setdefault(result[0], []).append(result[1])
    rows = []
    for back in range(WINDOW_DAYS - 1, -1, -1):
        day = (today - timedelta(days=back)).strftime("%Y-%m-%d")
        minutes = [] if unreadable else by_day.get(day, [])
        rows.append({
            "day": day,
            "median_minutes": round(statistics.median(minutes), 1) if minutes else None,
            "p90_minutes": round(p90(minutes), 1) if minutes else None,
            "prs": len(by_day.get(day, [])),
            **missing_repos(unreadable),
        })
    return rows


MAX_RUNNERS = int(os.environ.get("MAX_RUNNERS", "16"))
PEAK_RULE = (
    "Peak: every runner slot is busy, i.e. jonas-label jobs in progress (GitHub started_at to completed_at) "
    "number at least MAX_RUNNERS while at least one jonas job is queued. A job counts when it was waiting "
    "(created_at to started_at) at some moment of peak; its queue wait is started_at minus created_at, "
    "or minus its turn in a one-at-a-time matrix. "
    "p90 per UTC day the job started. Busy slots come from GitHub job timestamps in the 12 runner repos, "
    "standing in for the controller's runner count. Proposed definition, awaiting Kevin's approval."
)


def add_jonas_interval(job: dict, intervals: list[tuple[str, str | None, str | None]]) -> None:
    if JONAS_LABEL in job.get("labels", []) and job.get("created_at"):
        intervals.append((job["created_at"], job.get("started_at"), job.get("completed_at")))


def peak_windows(intervals: list[tuple], now: datetime) -> list[tuple[datetime, datetime]]:
    changes: dict[datetime, list[int]] = {}
    for created, started, completed in intervals:
        stopped = parse(completed) if completed else now
        queue_end = parse(started) if started else stopped
        steps = [(parse(created), 0, 1), (queue_end, 0, -1)]
        if started:
            steps += [(parse(started), 1, 0), (stopped, -1, 0)]
        for moment, busy, queued in steps:
            change = changes.setdefault(moment, [0, 0])
            change[0] += busy
            change[1] += queued
    windows, busy, queued, opened = [], 0, 0, None
    for moment in sorted(changes):
        busy, queued = busy + changes[moment][0], queued + changes[moment][1]
        at_peak = busy >= MAX_RUNNERS and queued > 0
        if at_peak and opened is None:
            opened = moment
        elif not at_peak and opened is not None:
            windows.append((opened, moment))
            opened = None
    if opened is not None and now > opened:
        windows.append((opened, now))
    return windows


def queued_at_peak(created: datetime, started: datetime, windows: list[tuple[datetime, datetime]]) -> bool:
    index = bisect.bisect_left([window[0] for window in windows], started) - 1
    return index >= 0 and windows[index][1] > created


def peak_minutes_on(day: str, windows: list[tuple[datetime, datetime]]) -> float:
    start = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    seconds = sum(max(0.0, (min(close, end) - max(open_, start)).total_seconds()) for open_, close in windows)
    return round(seconds / 60, 1)


def peak_queue_by_day(intervals: list[tuple], now: datetime) -> list[dict]:
    windows = peak_windows(intervals, now)
    waits: dict[str, list[float]] = {}
    for created, started, _ in intervals:
        if started and parse(started) > parse(created) and queued_at_peak(parse(created), parse(started), windows):
            waits.setdefault(started[:10], []).append((parse(started) - parse(created)).total_seconds())
    rows = []
    for back in range(WINDOW_DAYS - 1, -1, -1):
        day = (now - timedelta(days=back)).strftime("%Y-%m-%d")
        seconds = waits.get(day, [])
        rows.append({
            "day": day,
            "p90_seconds": round(p90(seconds), 1) if seconds else None,
            "jobs": len(seconds),
            "peak_minutes": peak_minutes_on(day, windows),
        })
    return rows


PICKUP_TARGET_SECONDS = {"warm": 60, "cold": 180}
WAITING_STATUSES = ("queued", "waiting", "pending", "requested")
PICKUP_RULE = (
    "Pickup = started_at minus created_at for every jonas-label job created that UTC day in the 12 runner repos. "
    "Skipped jobs are left out. "
    "Jobs carried over from an earlier attempt are left out. "
    "A matrix that only ever runs one job at a time counts each later job from when the job before it finished, "
    "and leaves out one that never started while another was still running. "
    "Other jobs that never started still count: a job still waiting counts its wait so far, a job that ended without "
    "a runner (cancelled while queued) counts created to completed, so dropping jobs cannot improve the number. "
    "Busy = at least one other jonas job was running when the job was queued; idle = none was. Busy does not "
    "mean a spare runner was waiting, and idle does not mean one had to be started. p95 and average per day "
    "for each, over the same jobs. Target p95 under 60 s busy and under 180 s idle, breached when the day's "
    "p95 is over target; the averages have no target. Proposed target, awaiting Kevin's confirmation. "
    "Stored metric names keep the earlier words: warm is busy, cold is idle."
)


HANDOFF_SECONDS = 10


def matrix_groups(jobs: list[dict]) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for job in jobs:
        name = job.get("name") or ""
        labelled = JONAS_LABEL in job.get("labels", [])
        if labelled and name.endswith(")") and " (" in name and job.get("conclusion") != "skipped":
            groups.setdefault(name.split(" (")[0], []).append(job)
    return {name: group for name, group in groups.items() if len(group) > 1}


def had_runner(job: dict) -> bool:
    return job.get("status") not in WAITING_STATUSES and bool(job.get("runner_name") and job.get("started_at"))


def ran_side_by_side(ran: list[dict]) -> bool:
    ordered = sorted(ran, key=lambda job: parse(job["started_at"]))
    return any(not first.get("completed_at") or parse(second["started_at"]) < parse(first["completed_at"])
               for first, second in pairwise(ordered))


def slot_freed(job: dict, ran: list[dict], until: datetime) -> str | None:
    finished = [other["completed_at"] for other in ran
                if other is not job and other.get("completed_at") and parse(other["completed_at"]) <= until]
    return max(finished, key=parse, default=None)


def handed_over(job: dict, ran: list[dict]) -> bool:
    started = parse(job["started_at"])
    freed = slot_freed(job, ran, started)
    if not freed or parse(freed) <= parse(job["created_at"]):
        return False
    return (started - parse(freed)).total_seconds() <= HANDOFF_SECONDS


def one_at_a_time(group: list[dict]) -> bool:
    ran = [job for job in group if had_runner(job)]
    return not ran_side_by_side(ran) and any(handed_over(job, ran) for job in ran)


def proven_matrices(found: list[tuple[str, dict, list[dict]]]) -> set[tuple[str, str]]:
    return {(repo, name) for repo, _, jobs in found
            for name, group in matrix_groups(jobs).items() if one_at_a_time(group)}


def behind_own_matrix(job: dict, ran: list[dict], now: datetime) -> dict:
    if had_runner(job):
        until = parse(job["started_at"])
    else:
        until = parse(job["completed_at"]) if job.get("completed_at") else now
        if any(not other.get("completed_at") or parse(other["completed_at"]) > until
               for other in ran if parse(other["started_at"]) <= until):
            return {**job, "held_by_matrix": True}
    freed = slot_freed(job, ran, until)
    if not freed or parse(freed) <= parse(job["created_at"]):
        return job
    return {**job, "created_at": freed}


def without_matrix_holds(repo: str, jobs: list[dict], proven: set[tuple[str, str]], now: datetime) -> list[dict]:
    adjusted: dict[int, dict] = {}
    for name, group in matrix_groups(jobs).items():
        ran = [job for job in group if had_runner(job)]
        if one_at_a_time(group):
            held = group
        elif (repo, name) in proven and not ran_side_by_side(ran):
            held = [job for job in group if not had_runner(job)]
        else:
            continue
        adjusted.update({id(job): behind_own_matrix(job, ran, now) for job in held})
    return [adjusted.get(id(job), job) for job in jobs]


def pickup_wait(created: str, started: str | None, completed: str | None, now: datetime) -> tuple[float, bool]:
    if started:
        return (parse(started) - parse(created)).total_seconds(), True
    return ((parse(completed) if completed else now) - parse(created)).total_seconds(), False


def add_pickup(job: dict, pickups: list[tuple]) -> None:
    if JONAS_LABEL not in job.get("labels", []) or not job.get("created_at"):
        return
    if job.get("conclusion") == "skipped" or job.get("held_by_matrix"):
        return
    if job.get("completed_at") and parse(job["completed_at"]) < parse(job["created_at"]):
        return
    ran = job.get("status") not in WAITING_STATUSES and bool(job.get("runner_name"))
    pickups.append((job["created_at"], job.get("started_at") if ran else None, job.get("completed_at")))


def p95(values: list[float]) -> float:
    return statistics.quantiles(values, n=20, method="inclusive")[18] if len(values) > 1 else values[0]


def pickup_by_day(pickups: list[tuple], now: datetime) -> list[dict]:
    running = [(parse(started), parse(completed) if completed else now)
               for _, started, completed in pickups if started]
    days: dict[tuple[str, str], list[tuple[float, bool]]] = {}
    for created, started, completed in pickups:
        moment = parse(created)
        regime = "warm" if any(begin <= moment < end for begin, end in running) else "cold"
        days.setdefault((created[:10], regime), []).append(pickup_wait(created, started, completed, now))
    rows = []
    for back in range(WINDOW_DAYS - 1, -1, -1):
        day = (now - timedelta(days=back)).strftime("%Y-%m-%d")
        row: dict = {"day": day}
        for regime, target in PICKUP_TARGET_SECONDS.items():
            waits = days.get((day, regime), [])
            seconds = [wait for wait, _ in waits]
            value = round(p95(seconds), 1) if waits else None
            row[regime] = {
                "p95_seconds": value,
                "avg_seconds": round(statistics.fmean(seconds), 1) if waits else None,
                "jobs": len(waits),
                "never_started": sum(not ran for _, ran in waits),
                "target_seconds": target,
                "breached": value is not None and value > target,
            }
        rows.append(row)
    return rows


def compute_snapshot() -> dict:
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%d")
    tally = {"pickups": [], "jonas_minutes": 0.0, "all_minutes": 0.0, "jobs": 0, "never_started": 0}
    prs: dict[str, dict] = {}
    runner_days: dict[str, dict] = {}
    minute_days: dict[str, dict] = {}
    jonas_intervals: list[tuple] = []
    pickups: list[tuple] = []
    found, unreadable = readable_runs(since)
    proven = proven_matrices(found)
    for repo, run, jobs in found:
        for job in without_matrix_holds(repo, jobs, proven, now):
            add_job(job, tally)
            add_runner_outcome(repo, job, runner_days)
            add_minutes_by_day(job, minute_days)
            add_jonas_interval(job, jonas_intervals)
            add_pickup(job, pickups)
        if run.get("event") == "pull_request":
            add_pr_run(repo, run, prs)
    started_pickups, jonas_minutes, all_minutes = tally["pickups"], tally["jonas_minutes"], tally["all_minutes"]
    ci_minutes = [result[1] for result in map(push_to_green, prs.values()) if result]
    complete_ci_minutes = [] if unreadable else ci_minutes
    return {
        "generated_at": now.isoformat(),
        "window_days": WINDOW_DAYS,
        "repos": len(REPOS),
        "jobs_seen": tally["jobs"],
        "jonas_jobs_never_started": tally["never_started"],
        "pickup_seconds_p50": statistics.median(started_pickups) if started_pickups else None,
        "pickup_seconds_p90": (
            statistics.quantiles(started_pickups, n=DECILES)[8] if len(started_pickups) >= DECILES else None
        ),
        "pickup_sample": len(started_pickups),
        "pickup_by_day": pickup_by_day(pickups, now),
        "pickup_rule": PICKUP_RULE,
        "jonas_minutes_share_pct": (
            round(100 * jonas_minutes / all_minutes, 1) if all_minutes and not unreadable else None),
        "jonas_minutes_share_by_day": jonas_share_by_day(minute_days, now, unreadable),
        "ci_minutes_per_pr_median": (
            round(statistics.median(complete_ci_minutes), 1) if complete_ci_minutes else None),
        "ci_minutes_per_pr_p90": round(p90(complete_ci_minutes), 1) if complete_ci_minutes else None,
        "ci_minutes_per_pr_sample": len(ci_minutes),
        "ci_per_pr_by_day": ci_per_pr_by_day(prs, now, unreadable),
        "ci_per_pr_rule": CI_PER_PR_RULE,
        "runner_success_by_day": runner_success_by_day(runner_days),
        "runner_failure_rule": RUNNER_FAILURE_RULE,
        "max_runners": MAX_RUNNERS,
        "peak_queue_by_day": peak_queue_by_day(jonas_intervals, now),
        "peak_rule": PEAK_RULE,
    }


def main() -> None:
    text = json.dumps(compute_snapshot(), indent=2) + "\n"
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
