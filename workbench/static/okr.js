const NOT_INSTRUMENTED = 'not instrumented yet';
const NOT_IN_SNAPSHOT = 'not in this snapshot yet (refresh it)';
const RETRY_MS = 15000;
const NOT_LOADED = 'could not load, trying again every 15 seconds';
const ROWS = [
  {
    title: 'Redispatches against unchanged blockers',
    ticket: 'BENCH-253',
    live: '/api/okr/redispatches',
    value: redispatchDays,
    note: 'Target is zero over seven UTC days, including today. Counts a dispatched attempt once when it ends '
      + 'on the same dependency, container environment error or matching blocker reason as the previous attempt. '
      + 'Wording changes can hide repeats. A dash means no dispatched runs ended blocked.',
  },
  {
    title: 'Bullpen commits touching supervisor.ts',
    ticket: 'BENCH-232 · I-M4',
    live: '/api/okr/history?metric=bullpen_supervisor_touch_pct',
    value: supervisorShare,
    note: 'Target: below 15%. Last 100 commits on Bullpen main touching src/coordinator/supervisor.ts, '
      + 'as a share of all 100. Merges compared with the first parent. Sampled daily in UTC.',
  },
  {
    title: 'Agent runs blocked by test restrictions',
    ticket: 'BENCH-229 · I-M3',
    live: '/api/okr/test-restrictions',
    value: restrictionDays,
    note: 'Reduce avoidable test-policy blocks. Counts each claimed run ending in a reported test budget or policy block once. '
      + 'Excludes ordinary assertion failures and retries within a run. Estimated from blocker wording since Dec 19, 2026. '
      + 'Seven UTC days, today partial. A dash means no agent blocks were observed.',
  },
  {
    title: 'Runner job pickup time (queued to started), p95',
    ticket: 'BENCH-207',
    value: (s) => (s.pickup_by_day ? pickupDays(s.pickup_by_day) : NOT_IN_SNAPSHOT),
    note: 'Proposed target, awaiting confirmation: p95 under 60 s warm (a jonas job already running when queued) '
      + 'and under 3 min cold (scale-up from zero). Every queued jonas job counts, including jobs still waiting '
      + 'or cancelled before a runner took them. By UTC day queued, last 7 days (today is partial), 12 runner repos',
  },
  {
    title: '% of Actions minutes on the Jonas runner',
    ticket: 'BENCH-211',
    value: (s) => (s.jonas_minutes_share_by_day ? shareDays(s) : NOT_IN_SNAPSHOT),
    note: 'Job minutes, jonas label vs all jobs (GitHub-hosted and any other self-hosted), 12 runner repos, '
      + 'by UTC day the job finished, last 7 days (today is partial)',
  },
  {
    title: 'CI time per PR (push to green), median and p90',
    ticket: 'BENCH-214',
    value: (s) => (s.ci_per_pr_by_day ? ciDays(s) : NOT_IN_SNAPSHOT),
    note: 'Per PR: first push (first pull_request workflow run) to every run on one head commit finished green. '
      + 'PRs that never went green are left out. 12 runner repos, by UTC day the PR went green, last 7 days '
      + '(today is partial)',
  },
  {
    title: 'Runner job success rate (runner-caused failures)',
    ticket: 'BENCH-210',
    value: (s) => (s.runner_success_by_day ? runnerDays(s.runner_success_by_day) : NOT_IN_SNAPSHOT),
    note: 'Rule (approved Dec 18): a job counts as a runner failure only if GitHub loses the runner, or the job dies '
      + 'during runner setup. Every other failure is a code failure and is left out. '
      + 'Rate = succeeded / (succeeded + runner failures), jonas-label jobs, by UTC day finished',
  },
  {
    title: 'Workbench auth coverage (% requests authenticated)',
    ticket: 'BENCH-212',
    live: '/api/okr/auth-coverage',
    value: (days) => (days ? coverageDays(days) : 'sign in to Workbench to see it'),
    note: 'Live from Workbench: authenticated API requests / all API requests (reads included), by UTC day. '
      + 'Static files, health checks and sign-in are not counted',
  },
  {
    title: 'Time to recover after a Jonas restart or reboot',
    ticket: 'BENCH-213',
    live: '/api/okr/restarts',
    value: (report) => (report ? restartLines(report) : 'sign in to Workbench to see it'),
    note: 'Live from Workbench, last 30 days. Start: process or container start, or host boot after a reboot. '
      + 'End: first health check 200 (web apps) or first job started (runner, controller). Workbench records its '
      + 'own restarts; other services post theirs to /api/okr/restarts',
  },
  { title: 'Workbench MCP call success rate', ticket: 'BENCH-197', value: () => NOT_INSTRUMENTED, note: 'Needs call outcome recording' },
  {
    title: 'Runner queue time at peak (all runners busy), p90',
    ticket: 'BENCH-215',
    value: (s) => (s.peak_queue_by_day ? peakDays(s) : NOT_IN_SNAPSHOT),
    note: 'Proposed rule, awaiting approval. Peak: jonas jobs in progress reach MAX_RUNNERS (default 16) while '
      + 'a jonas job is queued. Wait = started minus queued, for jobs that waited during peak. p90 by UTC day the '
      + 'job started, last 7 days (today is partial). Busy slots from GitHub job timestamps, 12 runner repos',
  },
  {
    title: 'Agent task completion rate (no retry or manual fix)',
    ticket: 'BENCH-216',
    live: '/api/okr/agent-completion',
    value: (report) => (report ? completionDays(report) : 'sign in to Workbench to see it'),
    note: 'Live from Workbench task events, last 30 days, by UTC day the task reached done. Proposed rule, '
      + 'awaiting approval. Manual fix: a human edit to the task or its result (any field, status included) from '
      + 'done until 24 hours later; comments and review approvals are not edits. Retry: claimed more than once '
      + '(after a release, block, expired lease, takeover or changes requested). Rate = clean / tasks an agent '
      + 'claimed that reached done. Days under 24 hours old are provisional',
  },
  {
    title: 'Idea to live, median per week (Bullpen-shipped work)',
    ticket: 'BENCH-247',
    live: '/api/okr/idea-to-live',
    value: (report) => (report ? ideaToLiveWeeks(report) : 'sign in to Workbench to see it'),
    note: 'Live from Workbench, last 4 weeks (Monday to Sunday UTC, by the day the ticket reached done; this week '
      + 'is partial). Per ticket: creation to the first delivery receipt with a release id. Bullpen-shipped: '
      + 'claimed by a Bullpen agent. Unknown: no ticket that week has a release link. Replaces the idea-to-live '
      + 'number on the retired Bullpen scoreboard',
  },
  {
    title: 'Time waiting on Kevin per shipped change, mean per week',
    ticket: 'BENCH-248',
    live: '/api/okr/waiting-on-kevin',
    value: (report) => (report ? waitingWeeks(report) : 'sign in to Workbench to see it'),
    note: 'Live from Workbench, last 4 weeks (Monday to Sunday UTC, by the day the ticket reached done; this week '
      + 'is partial). Per ticket: hours blocked with owner user, summed over its blocker history. Shipped: done and '
      + 'claimed by a Bullpen agent. Unknown: a block with no owner or recorded as Leon reviews. Replaces the '
      + 'time-waiting-on-Kevin number on the retired Bullpen scoreboard',
  },
  {
    title: 'Rework rate on shipped changes, share per week',
    ticket: 'BENCH-249',
    live: '/api/okr/rework',
    value: (report) => (report ? reworkWeeks(report) : 'sign in to Workbench to see it'),
    note: 'Live from Workbench, last 4 weeks (Monday to Sunday UTC, by the day the ticket first reached done; recent '
      + 'weeks can still gain rework). Rework: after its first done the ticket went back to ready, or was blocked '
      + 'for a review finding. Shipped: claimed by a Bullpen agent. Unknown: a later block with no readable blocker, '
      + 'or no done event in its history. Replaces the rework number on the retired Bullpen scoreboard',
  },
  {
    title: 'Claude usage per shipped change, estimate, mean per week',
    ticket: 'BENCH-250',
    live: '/api/okr/claude-usage',
    value: (report) => (report ? usageWeeks(report) : 'sign in to Workbench to see it'),
    note: 'Estimate, not a bill (ccusage method: list-price dollars from token counts; no billing source). Live from '
      + 'Workbench, last 4 weeks (Monday to Sunday UTC, by the day the ticket reached done; this week is partial). '
      + 'Per ticket: the usage Bullpen reported for it, summed over every attempt. Shipped: done and claimed by a '
      + 'Bullpen agent. Unknown: no usage reported for the ticket, or a report without an estimate. Replaces the '
      + 'Claude usage number on the retired Bullpen scoreboard and the cancelled cost per merged PR',
  },
];

function supervisorShare(rows) {
  const sample = rows?.at(-1);
  if (sample?.value == null) return 'No sample available';
  const { touches, commits } = sample.detail;
  const status = sample.value < 15 ? 'On target' : 'Off target';
  const age = Date.now() - Date.parse(sample.sampled_at);
  const freshness = age > 36 * 60 * 60 * 1000 ? ' · overdue' : '';
  return sample.value + '% · ' + status + '\n' + touches + ' of ' + commits + ' commits\n' + sample.day + freshness;
}

function redispatchDays(report) {
  if (!report) return 'Report unavailable';
  if (!report.observed) return 'No blocked dispatches observed';
  const lines = report.daily.map((d) => d.day + ' · ' + (d.repeats ?? '—'));
  const status = report.repeats === 0 ? 'On target' : 'Off target';
  return [report.repeats + ' repeats · ' + status, 'Across ' + report.observed + ' blocked runs', ...lines].join('\n');
}

function restrictionDays(report) {
  if (!report) return 'Report unavailable';
  if (!report.observed) return 'No agent blocks observed yet';
  const lines = report.daily.map((d) => d.day + ' · ' + (d.blocked ?? '—'));
  return [report.blocked + ' of ' + report.observed + ' blocked runs (7 days)', ...lines].join('\n');
}

function shareDays(s) {
  const days = s.jonas_minutes_share_by_day.map((d) => {
    const total = d.jonas_minutes + d.github_hosted_minutes + d.other_self_hosted_minutes;
    if (d.share_pct === null) return `${d.day}: no job minutes`;
    return `${d.day}: ${d.share_pct}% (${d.jonas_minutes} of ${Math.round(total * 10) / 10} min)`;
  });
  return [`7 days: ${s.jonas_minutes_share_pct}%`, ...days].join('\n');
}

function ciDays(s) {
  const days = s.ci_per_pr_by_day.map((d) => (d.prs
    ? `${d.day}: median ${d.median_minutes} min · p90 ${d.p90_minutes} min (${d.prs} PR${d.prs === 1 ? '' : 's'})`
    : `${d.day}: no PRs went green`));
  const total = s.ci_minutes_per_pr_sample
    ? `7 days: median ${s.ci_minutes_per_pr_median} min · p90 ${s.ci_minutes_per_pr_p90} min `
      + `(${s.ci_minutes_per_pr_sample} PRs)`
    : '7 days: no PRs went green';
  return [total, ...days].join('\n');
}

function pickupDays(days) {
  const part = (name, r) => {
    if (!r.jobs) return `${name} no jobs`;
    const waiting = r.never_started ? `, ${r.never_started} never started` : '';
    const mark = r.breached ? ' over target' : '';
    return `${name} p95 ${r.p95_seconds}s${mark} (${r.jobs} job${r.jobs === 1 ? '' : 's'}${waiting})`;
  };
  return days.map((d) => `${d.day}: ${part('warm', d.warm)} · ${part('cold', d.cold)}`).join('\n');
}

function peakDays(s) {
  return s.peak_queue_by_day.map((d) => {
    const peak = `${d.peak_minutes} min at ${s.max_runners} busy`;
    if (!d.jobs) return `${d.day}: no jobs waited at peak (${peak})`;
    return `${d.day}: p90 ${d.p90_seconds}s (${d.jobs} job${d.jobs === 1 ? '' : 's'}, ${peak})`;
  }).join('\n');
}

function runnerDays(days) {
  if (!days.length) return 'no jonas jobs finished in the window';
  return days.map((d) => {
    const rate = d.rate_pct === null ? 'no counted jobs' : `${d.rate_pct}%`;
    const unchecked = d.code_failures_unchecked ? `, ${d.code_failures_unchecked} not checked for a lost runner` : '';
    return `${d.day}: ${rate} (${d.succeeded} ok, ${d.runner_failures} runner, `
      + `${d.code_failures_excluded} code left out${unchecked})`;
  }).join('\n');
}

function coverageDays(days) {
  if (!days.length) return 'no requests counted yet';
  return days.slice().reverse().map((d) => {
    const total = d.authenticated + d.unauthenticated;
    return `${d.day}: ${d.coverage_pct === null ? 'no requests' : `${d.coverage_pct}%`} `
      + `(${d.authenticated} of ${total} requests)`;
  }).join('\n');
}

function completionDays(report) {
  const total = report.done ? `30 days: ${report.rate_pct}% (${report.clean} of ${report.done} clean)` : '30 days: no agent tasks done';
  const days = report.daily.filter((d) => d.done).reverse().map((d) => `${d.day}: ${d.rate_pct}% `
    + `(${d.clean} of ${d.done} clean; ${d.retried} retried, ${d.manually_fixed} fixed by hand)`
    + (d.provisional ? ', provisional' : ''));
  return [total, ...days].join('\n');
}

function ideaToLiveWeeks(report) {
  return report.weekly.slice().reverse().map((w) => {
    const median = w.median_hours === null ? 'unknown' : `median ${w.median_hours} h`;
    const missing = w.missing_release ? `, ${w.missing_release} without a release link` : '';
    return `week of ${w.week}: ${median} (${w.linked} of ${w.shipped} shipped${missing})`;
  }).join('\n');
}

function waitingWeeks(report) {
  return report.weekly.slice().reverse().map((w) => {
    if (!w.shipped) return `week of ${w.week}: unknown (nothing shipped)`;
    const mean = w.mean_hours === null ? 'unknown' : `${w.mean_hours} h per change (${w.total_hours} h total)`;
    const unknown = w.unknown ? `, ${w.unknown} unknown` : '';
    return `week of ${w.week}: ${mean} (${w.known} of ${w.shipped} shipped${unknown})`;
  }).join('\n');
}

function reworkWeeks(report) {
  return report.weekly.slice().reverse().map((w) => {
    if (!w.shipped) return `week of ${w.week}: unknown (nothing shipped)`;
    const share = w.rework_pct === null ? 'unknown' : `${w.rework_pct}% rework`;
    const unknown = w.unknown ? `, ${w.unknown} unknown` : '';
    return `week of ${w.week}: ${share} (${w.rework} of ${w.known} shipped${unknown})`;
  }).join('\n');
}

function usageWeeks(report) {
  return report.weekly.slice().reverse().map((w) => {
    if (!w.shipped) return `week of ${w.week}: unknown (nothing shipped)`;
    const mean = w.mean_usd === null ? 'unknown' : `~$${w.mean_usd.toFixed(2)} per change (~$${w.total_usd.toFixed(2)} total)`;
    const unknown = w.unknown ? `, ${w.unknown} unknown` : '';
    return `week of ${w.week}: ${mean} (${w.known} of ${w.shipped} shipped${unknown})`;
  }).join('\n');
}

function clock(seconds) {
  return seconds === null ? '…' : new Date(seconds * 1000).toISOString().slice(0, 19).replace('T', ' ');
}

function restartLines(report) {
  if (!report.restarts.length) return 'no restarts recorded in the last 30 days';
  const mean = report.mean_recovery_seconds === null ? 'none recovered yet' : `${report.mean_recovery_seconds}s`;
  const lines = report.restarts.map((r) => `${r.service}: ${clock(r.started_at)} → ${clock(r.ready_at)} UTC `
    + `(${r.recovery_seconds === null ? 'not recovered' : `${r.recovery_seconds}s`}, ${r.start_event})`);
  return [`30 days: mean ${mean} over ${report.recovered} restart${report.recovered === 1 ? '' : 's'}`
    + (report.not_recovered ? `, ${report.not_recovered} not recovered` : ''), ...lines].join('\n');
}

function liveValue(row, report) {
  return answered(report) ? row.value(report.loaded ? report.result : null) : NOT_LOADED;
}

function answered(report) {
  return report.loaded || report.denied;
}

function renderRows(snapshot, live) {
  const body = document.getElementById('rows');
  body.replaceChildren();
  for (const row of ROWS) {
    const tr = document.createElement('tr');
    let value = NOT_INSTRUMENTED;
    if (row.live) value = liveValue(row, live[row.live]);
    else if (snapshot) value = row.value(snapshot);
    tr.innerHTML = `<td>${row.title}<br><span class="muted">${row.ticket}</span></td>`
      + `<td></td><td class="muted">${row.note}</td>`;
    tr.children[1].textContent = value;
    body.appendChild(tr);
  }
}

function api(path) {
  const signal = AbortSignal.timeout(WorkbenchConnection.timeoutFor('GET'));
  return WorkbenchConnection.settle(() => fetch(path, { cache: 'no-store', signal }));
}

async function load() {
  const stored = await api('/okr.json');
  const snapshot = stored.loaded ? stored.result : null;
  document.getElementById('generated').textContent = snapshot
    ? `GitHub data generated ${snapshot.generated_at} (refresh: python3 scripts/okr_github.py workbench/static/okr.json)`
    : 'No snapshot loaded.';
  const paths = ROWS.filter((row) => row.live).map((row) => row.live);
  const reports = await Promise.all(paths.map(api));
  renderRows(snapshot, Object.fromEntries(paths.map((path, index) => [path, reports[index]])));
  return [stored, ...reports].every(answered);
}

function scheduleRetry(again) {
  setTimeout(again, RETRY_MS);
}

WorkbenchConnection.keepTrying(load, scheduleRetry);
