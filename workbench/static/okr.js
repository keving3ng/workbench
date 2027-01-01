const RETRY_MS = 15000;
const ASK_DAYS_SHOWN = 7;
const NOT_LOADED = 'could not load, trying again every 15 seconds';
const ASK_SOURCES = {
  leon: 'Leon',
  bullpen: 'Bullpen',
  keg_stamper: 'Keg Stamper',
  threads: 'project threads',
  mac_prompts: 'Mac permission prompts',
  tickets: 'tickets',
  project_chat: 'project chat',
};
const ASK_CATEGORIES = {
  decision: 'decisions',
  approval: 'approvals',
  manual_step: 'steps by hand',
  permission: 'permission clicks',
  closing: 'closing or tidying up',
};
const ROWS = [
  {
    title: 'What the system asks of Kevin, per day',
    ticket: 'BENCH-339',
    live: '/api/okr/asks-of-kevin',
    value: (report) => (report ? askDays(report) : 'sign in to Workbench to see it'),
    note: 'Target: 40 a day or fewer. Each question, approval, step by hand, permission prompt or ticket to close counts '
      + 'once, on the UTC day it first reached Kevin; the same ask within seven days is one ask, and an ask that shows '
      + 'up in two places within three days counts in one. The sources add up to the total, and so do the categories. '
      + 'A source that has not reported is not measured, never zero, and that day has no total. Project threads are '
      + 'found by wording, so they are an estimate; one the coordinator answered itself does not count. Keg Stamper '
      + 'covers Bullpen releases, and ticket starts from the day Bullpen began to record who approved them. '
      + 'Last 7 days, today left out.',
  },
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
    note: 'Target: below 15%. Share of the last 100 commits on Bullpen main, merges left out, '
      + 'that touch src/coordinator/supervisor.ts. Reported by Bullpen daily in UTC.',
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
    title: 'Runner job pickup time (queued to started), p95 and average',
    ticket: 'BENCH-207',
    history: [
      {
        metric: 'runner_pickup_seconds_p95_warm', label: 'Busy (other jobs running)', valueLabel: 'p95', unit: 's',
        companion: { metric: 'runner_pickup_seconds_avg_warm', label: 'average' },
        note: (d) => `${detailField(d, 'jobs')} jobs, ${detailField(d, 'never_started')} never started`,
      },
      {
        metric: 'runner_pickup_seconds_p95_cold', label: 'Idle (no jobs running)', valueLabel: 'p95', unit: 's',
        companion: { metric: 'runner_pickup_seconds_avg_cold', label: 'average' },
        note: (d) => `${detailField(d, 'jobs')} jobs, ${detailField(d, 'never_started')} never started`,
      },
    ],
    note: 'Busy: at least one other jonas job was already running when this one was queued. Idle: none was. '
      + 'Busy does not mean a spare runner was waiting. Proposed target, awaiting confirmation: p95 under 60 s '
      + 'busy and under 3 min idle. The average covers the same jobs and has no target. Every queued jonas job '
      + 'counts, including jobs still waiting or cancelled before a runner took them. '
      + 'A one-at-a-time matrix job counts from when its turn came. By UTC day queued, '
      + 'last 7 days (today is partial), 12 runner repos',
  },
  {
    title: '% of Actions minutes on the Jonas runner',
    ticket: 'BENCH-211',
    history: [{ metric: 'jonas_minutes_share_pct', label: 'share', unit: '%' }],
    note: 'Job minutes, jonas label vs all jobs (GitHub-hosted and any other self-hosted), 12 runner repos, '
      + 'by UTC day the job finished, last 7 days (today is partial)',
  },
  {
    title: 'CI time per PR (push to green), median and p90',
    ticket: 'BENCH-214',
    history: [
      { metric: 'ci_minutes_per_pr_median', label: 'median', unit: 'min', note: (d) => `${detailField(d, 'prs')} PRs` },
      { metric: 'ci_minutes_per_pr_p90', label: 'p90', unit: 'min', note: (d) => `${detailField(d, 'prs')} PRs` },
    ],
    note: 'Per PR: first push (first pull_request workflow run) to every run on one head commit finished green. '
      + 'PRs that never went green are left out. 12 runner repos, by UTC day the PR went green, last 7 days '
      + '(today is partial)',
  },
  {
    title: 'Runner job success rate (runner-caused failures)',
    ticket: 'BENCH-210',
    history: [{
      metric: 'runner_success_pct', label: 'success', unit: '%',
      note: runnerCounts,
    }],
    note: 'Rule (approved Dec 18): a job counts as a runner failure only if GitHub loses the runner, or the job dies '
      + 'during runner setup. Every other failure is a code failure and is left out. '
      + 'Rate = succeeded / (succeeded + runner failures), jonas-label jobs, by UTC day finished. '
      + 'Not checked: failed or cancelled jobs whose details GitHub would not show; that day has no rate',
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
  {
    title: 'Workbench MCP call success rate',
    ticket: 'BENCH-197',
    history: [{
      metric: 'mcp_call_success_pct', label: 'success', unit: '%',
      note: (d) => `${detailField(d, 'ok')} ok, ${detailField(d, 'error')} errors, ${detailField(d, 'refused')} refused`,
    }],
    note: 'Live from Workbench: tool calls that returned a result / all tools/call requests the MCP adapter '
      + 'reported, by UTC day. Errors are calls the server or network failed; refused are calls the adapter '
      + 'rejected before sending (unknown tool, missing or invalid arguments)',
  },
  {
    title: 'Runner queue time at peak (all runners busy), p90',
    ticket: 'BENCH-215',
    history: [{ metric: 'runner_queue_seconds_at_peak_p90', label: 'p90', unit: 's', note: (d) => `${detailField(d, 'jobs')} jobs at peak` }],
    note: 'Proposed rule, awaiting approval. Peak: jonas jobs in progress reach MAX_RUNNERS (default 16) while '
      + 'a jonas job is queued. Wait = started minus queued, for jobs that waited during peak. p90 by UTC day the '
      + 'job started, last 7 days (today is partial). Busy slots from GitHub job timestamps, 12 runner repos',
  },
  {
    title: 'Agent task completion rate (no retry or manual fix)',
    ticket: 'BENCH-216',
    live: '/api/okr/agent-completion',
    value: (report) => (report ? completionDays(report) : 'sign in to Workbench to see it'),
    note: 'Live from Workbench task events, last 30 days, by UTC day the task reached done. Target 80%. '
      + 'Manual fix: a human edit to the task or its result (any field, status included) from '
      + 'done until 24 hours later; comments and review approvals are not edits. Retry: claimed more than once '
      + '(after a release, block, requeue, takeover or changes requested; renewing your own lapsed lease on a '
      + 'ticket still in progress does not count). Rate = clean / tasks an agent '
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

function runnerCounts(detail) {
  const unchecked = detail.code_failures_unchecked ? `, ${detail.code_failures_unchecked} not checked` : '';
  return `${detailField(detail, 'succeeded')} ok, ${detailField(detail, 'runner_failures')} runner failures${unchecked}`;
}

function namedCounts(counts, names) {
  return Object.entries(counts).filter(([, count]) => count).map(([key, count]) => `${names[key]} ${count}`).join(', ');
}

function askDay(day) {
  const sources = namedCounts(day.sources, ASK_SOURCES);
  if (day.total !== null) return `${day.day}: ${day.total} (${sources}; ${namedCounts(day.categories, ASK_CATEGORIES)})`;
  const missing = day.missing.map((source) => ASK_SOURCES[source]).join(', ');
  return `${day.day}: no total, ${missing} not measured (${sources || 'nothing else counted'})`;
}

function askDays(report) {
  const days = report.daily.filter((day) => day.day !== todayUtc()).slice(-ASK_DAYS_SHOWN).reverse().map(askDay);
  const missing = Object.entries(report.not_measured).map(([source, why]) => `${ASK_SOURCES[source]} (${why})`);
  return [...days, `Not measured: ${missing.join(', ')}`].join('\n');
}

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

const UNIT_FORMAT = {
  s: (value) => `${Math.round(value)} s`,
  min: (value) => `${value} min`,
  '%': (value) => `${value}%`,
};
const SECONDS_PER_HOUR = 3600;
const DAYS_SHOWN = 7;

function historyPath(metric) {
  return `/api/okr/history?metric=${encodeURIComponent(metric)}`;
}

function requestPaths() {
  return ROWS.flatMap((row) => {
    if (row.live) return [row.live];
    return (row.history ?? []).flatMap(partMetrics).map(historyPath);
  });
}

function partMetrics(part) {
  return part.companion ? [part.metric, part.companion.metric] : [part.metric];
}

function latestPerDay(samples) {
  const byDay = new Map();
  for (const sample of samples) byDay.set(sample.day, sample);
  return [...byDay.values()];
}

function sampleText(sample, unit) {
  return sample.value === null ? '—' : UNIT_FORMAT[unit](sample.value);
}

const DAILY_INTERVAL_HOURS = 24;
const OVERDUE_INTERVALS = 2;
const MS_PER_DAY = 86400000;

function ageHours(recordedAt) {
  return (Date.now() / 1000 - recordedAt) / SECONDS_PER_HOUR;
}

function ageText(recordedAt) {
  const hours = ageHours(recordedAt);
  const overdue = hours > OVERDUE_INTERVALS * DAILY_INTERVAL_HOURS ? ' · overdue' : '';
  return (hours < 1 ? 'recorded under 1 h ago' : `recorded ${Math.round(hours)} h ago`) + overdue;
}

function todayUtc() {
  return new Date().toISOString().slice(0, 10);
}

function dayEndSeconds(day) {
  return (Date.parse(`${day}T00:00:00Z`) + MS_PER_DAY) / 1000;
}

function isCompleteDay(sample) {
  return sample.day !== todayUtc() && sample.recorded_at >= dayEndSeconds(sample.day);
}

function detailField(detail, key) {
  return detail?.[key] ?? '—';
}

function valueText(day, part, companionDays) {
  const own = sampleText(day, part.unit);
  if (!part.companion) return own;
  const other = companionDays.get(day.day);
  return `${part.valueLabel} ${own}, ${part.companion.label} ${other ? sampleText(other, part.unit) : '—'}`;
}

function dayText(day, part, companionDays) {
  const label = day.day === todayUtc() ? ' so far' : '';
  const note = part.note ? ` (${part.note(day.detail ?? {})})` : '';
  return `${day.day}${label}: ${valueText(day, part, companionDays)}${note}`;
}

function headlineText(part, withValue, companionDays) {
  const complete = withValue.filter(isCompleteDay);
  const lastComplete = complete.at(-1);
  const headline = lastComplete ?? withValue.at(-1);
  if (!headline) return `${part.label}: no values yet`;
  const prefix = headline === withValue.at(-1) ? '' : 'last value ';
  return `${part.label} ${prefix}${dayText(headline, part, companionDays)} · ${ageText(headline.recorded_at)}`;
}

function partText(part, samples, companionDays) {
  const days = latestPerDay(samples);
  if (!days.length) return `${part.label}: no samples recorded yet`;
  const withValue = days.filter((day) => day.value !== null);
  const lines = days.slice(-DAYS_SHOWN).reverse().map((day) => dayText(day, part, companionDays));
  return [headlineText(part, withValue, companionDays), ...lines].join('\n');
}

function companionDaysOf(part, reports) {
  const report = part.companion ? reports[historyPath(part.companion.metric)] : null;
  const samples = report?.loaded ? report.result : [];
  return new Map(latestPerDay(samples).map((sample) => [sample.day, sample]));
}

function partValue(part, reports) {
  const report = reports[historyPath(part.metric)];
  if (!answered(report)) return NOT_LOADED;
  if (!report.loaded) return 'sign in to Workbench to see it';
  return partText(part, report.result, companionDaysOf(part, reports));
}

function historyValue(row, reports) {
  return row.history.map((part) => partValue(part, reports)).join('\n\n');
}

function rowValue(row, reports) {
  if (row.live) return liveValue(row, reports[row.live]);
  if (row.history) return historyValue(row, reports);
  return row.value();
}

function renderRows(reports) {
  const body = document.getElementById('rows');
  body.replaceChildren();
  for (const row of ROWS) {
    const tr = document.createElement('tr');
    tr.innerHTML = `<td>${row.title}<br><span class="muted">${row.ticket}</span></td>`
      + `<td></td><td class="muted">${row.note}</td>`;
    tr.id = rowId(row.ticket);
    tr.children[1].textContent = rowValue(row, reports);
    body.appendChild(tr);
  }
  highlightHashRow();
}

function rowId(ticket) {
  return `okr-${ticket.match(/BENCH-\d+/)[0].toLowerCase()}`;
}

let scrolledToHash = false;

function highlightHashRow() {
  const target = location.hash ? document.getElementById(location.hash.slice(1)) : null;
  if (!target) return;
  target.classList.add('hit');
  if (scrolledToHash) return;
  scrolledToHash = true;
  target.scrollIntoView({ block: 'center' });
}

function api(path) {
  const signal = AbortSignal.timeout(WorkbenchConnection.timeoutFor('GET'));
  return WorkbenchConnection.settle(() => fetch(path, { cache: 'no-store', signal }));
}

async function load() {
  const paths = requestPaths();
  const reports = await Promise.all(paths.map(api));
  renderRows(Object.fromEntries(paths.map((path, index) => [path, reports[index]])));
  return reports.every(answered);
}

function scheduleRetry(again) {
  setTimeout(again, RETRY_MS);
}

WorkbenchConnection.keepTrying(load, scheduleRetry);
