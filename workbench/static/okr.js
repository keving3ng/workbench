const NOT_INSTRUMENTED = 'not instrumented yet';
const NOT_IN_SNAPSHOT = 'not in this snapshot yet (refresh it)';
const ROWS = [
  {
    title: 'Runner job pickup time (queued to started)',
    ticket: 'BENCH-207',
    value: (s) => `p50 ${s.pickup_seconds_p50}s · p90 ${s.pickup_seconds_p90}s (n=${s.pickup_sample})`,
    note: 'GitHub job timestamps, jonas-label jobs, last 7 days',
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
    live: true,
    value: (days) => (days ? coverageDays(days) : 'sign in to Workbench to see it'),
    note: 'Live from Workbench: authenticated API requests / all API requests (reads included), by UTC day. '
      + 'Static files, health checks and sign-in are not counted',
  },
  { title: 'Time to recover after a Jonas restart or reboot', ticket: 'BENCH-213', value: () => NOT_INSTRUMENTED, note: 'Needs restart events recorded' },
  { title: 'Workbench MCP call success rate', ticket: 'BENCH-197', value: () => NOT_INSTRUMENTED, note: 'Needs call outcome recording' },
  { title: 'Runner queue time at peak (16 runners busy)', ticket: 'BENCH-215', value: () => NOT_INSTRUMENTED, note: 'Needs peak window definition' },
  { title: 'Agent task completion rate (no retry or manual fix)', ticket: 'BENCH-216', value: () => NOT_INSTRUMENTED, note: 'Needs manual-fix definition' },
  { title: 'Cost per merged PR', ticket: 'BENCH-217', value: () => NOT_INSTRUMENTED, note: 'Model spend source not wired in' },
];

// BENCH-211: 7-day total, then one line per day, e.g. "2026-12-17: 14.2% (30.5 of 214.8 min)".
function shareDays(s) {
  const days = s.jonas_minutes_share_by_day.map((d) => {
    const total = d.jonas_minutes + d.github_hosted_minutes + d.other_self_hosted_minutes;
    if (d.share_pct === null) return `${d.day}: no job minutes`;
    return `${d.day}: ${d.share_pct}% (${d.jonas_minutes} of ${Math.round(total * 10) / 10} min)`;
  });
  return [`7 days: ${s.jonas_minutes_share_pct}%`, ...days].join('\n');
}

// BENCH-214: 7-day figure, then one line per day, e.g. "2026-12-17: median 6.5 min · p90 21.0 min (4 PRs)".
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

// BENCH-210: one line per day, e.g. "2026-12-17: 96.0% (24 ok, 1 runner failure, 3 code failures left out)".
function runnerDays(days) {
  if (!days.length) return 'no jonas jobs finished in the window';
  return days.map((d) => {
    const rate = d.rate_pct === null ? 'no counted jobs' : `${d.rate_pct}%`;
    const unchecked = d.code_failures_unchecked ? `, ${d.code_failures_unchecked} not checked for a lost runner` : '';
    return `${d.day}: ${rate} (${d.succeeded} ok, ${d.runner_failures} runner, `
      + `${d.code_failures_excluded} code left out${unchecked})`;
  }).join('\n');
}

// BENCH-212: one line per day, newest first, e.g. "2026-12-18: 82.5% (165 of 200 requests)".
function coverageDays(days) {
  if (!days.length) return 'no requests counted yet';
  return days.slice().reverse().map((d) => {
    const total = d.authenticated + d.unauthenticated;
    return `${d.day}: ${d.coverage_pct === null ? 'no requests' : `${d.coverage_pct}%`} `
      + `(${d.authenticated} of ${total} requests)`;
  }).join('\n');
}

function renderRows(snapshot, coverage) {
  const body = document.getElementById('rows');
  for (const row of ROWS) {
    const tr = document.createElement('tr');
    let value = NOT_INSTRUMENTED;
    if (row.live) value = row.value(coverage);
    else if (snapshot) value = row.value(snapshot);
    tr.innerHTML = `<td>${row.title}<br><span class="muted">${row.ticket}</span></td>`
      + `<td></td><td class="muted">${row.note}</td>`;
    tr.children[1].textContent = value;
    body.appendChild(tr);
  }
}

// Standalone page: app.js is not loaded here. It reads the static GitHub snapshot and Workbench's own counts.
async function api(path) {
  const response = await fetch(path, { cache: 'no-store' });
  return response.ok ? response.json() : null;
}

async function load() {
  const snapshot = await api('/okr.json');
  document.getElementById('generated').textContent = snapshot
    ? `GitHub data generated ${snapshot.generated_at} (refresh: python3 scripts/okr_github.py workbench/static/okr.json)`
    : 'No snapshot loaded.';
  renderRows(snapshot, await api('/api/okr/auth-coverage'));
}
load();
