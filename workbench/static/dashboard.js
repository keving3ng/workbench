'use strict';
(function (root) {
  // BENCH-151: the homepage throughput dashboard. Pure functions from the /api/dashboard
  // aggregate to markup strings (inline SVG plus small HTML pieces); app.js inserts the result.
  const W = 360;
  const H = 150;
  const PAD = { top: 10, right: 6, bottom: 20, left: 26 };
  const SERIES_SLOTS = 7;
  const WIP = [
    ['in_progress', 'In progress'],
    ['blocked', 'Blocked'],
    ['review', 'In review'],
    ['ready', 'Ready'],
    ['needs_spec', 'Needs spec'],
  ];
  const HEAT_LEVELS = [0, 1, 2, 4, 7];

  function esc(value) {
    const map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
    return String(value).replace(/[&<>"']/g, ch => map[ch]);
  }

  function niceMax(value) {
    if (value <= 4) return 4;
    const step = Math.pow(10, Math.floor(Math.log10(value)));
    const nice = [1, 2, 2.5, 5, 10].map(f => f * step).find(v => v >= value);
    return nice || 10 * step;
  }

  function shortDay(day) {
    return day.slice(5).replace('-', '/');
  }

  function duration(seconds) {
    if (seconds === null || seconds === undefined) return '–';
    if (seconds < 3600) return Math.max(1, Math.round(seconds / 60)) + 'm';
    if (seconds < 86400) return (seconds / 3600).toFixed(seconds < 36000 ? 1 : 0) + 'h';
    return (seconds / 86400).toFixed(1) + 'd';
  }

  // Series keep the slot of their key; "other" is always the neutral swatch.
  function slotFor(key, index) {
    return key === 'other' ? 'other' : 's' + ((index % SERIES_SLOTS) + 1);
  }

  function svgOpen(label, height) {
    return `<svg class="dash-svg" viewBox="0 0 ${W} ${height || H}" role="img" aria-label="${esc(label)}">`;
  }

  function grid(max, plotH) {
    const lines = [0, max / 2, max].map(v => {
      const y = PAD.top + plotH - (v / max) * plotH;
      const text = Number.isInteger(v) ? v : v.toFixed(1);
      return `<line class="dash-grid" x1="${PAD.left}" x2="${W - PAD.right}" y1="${y}" y2="${y}"/>` +
        `<text class="dash-axis" x="${PAD.left - 4}" y="${y + 3}" text-anchor="end">${text}</text>`;
    });
    return lines.join('');
  }

  function dayAxis(days, x, height) {
    const picks = [0, Math.floor((days.length - 1) / 2), days.length - 1];
    const anchors = ['start', 'middle', 'end'];
    return picks.map((i, n) => `<text class="dash-axis" x="${x(i)}" y="${height - 6}" text-anchor="${anchors[n]}">${shortDay(days[i])}</text>`).join('');
  }

  function legend(items) {
    const rows = items.map(item => `<li><span class="dash-swatch ${item.slot}"></span>${esc(item.label)}` +
      (item.value === undefined ? '' : ` <b>${esc(item.value)}</b>`) + '</li>');
    return `<ul class="dash-legend">${rows.join('')}</ul>`;
  }

  function stackedBars(chart, label, nameFor) {
    const days = chart.days || [];
    const series = chart.series || [];
    if (!days.length || !series.some(s => s.total)) return '<p class="dash-empty">Nothing in the last 30 days.</p>';
    const totals = days.map((_, i) => series.reduce((sum, s) => sum + s.counts[i], 0));
    const max = niceMax(Math.max(...totals));
    const plotW = W - PAD.left - PAD.right;
    const plotH = H - PAD.top - PAD.bottom;
    const step = plotW / days.length;
    const barW = Math.max(2, step - 2);
    const x = i => PAD.left + i * step + (step - barW) / 2;
    const bars = days.map((day, i) => {
      let base = PAD.top + plotH;
      const parts = [];
      const tip = [`${day}: ${totals[i]}`];
      series.forEach((s, n) => {
        const count = s.counts[i];
        if (!count) return;
        const h = (count / max) * plotH;
        base -= h;
        parts.push(`<rect class="dash-fill ${slotFor(s.key, n)}" x="${x(i)}" y="${base}" width="${barW}" height="${h}" rx="1.5"/>`);
        tip.push(`${nameFor(s.key)}: ${count}`);
      });
      const hit = `<rect class="dash-hit" x="${PAD.left + i * step}" y="${PAD.top}" width="${step}" height="${plotH}"/>`;
      return `<g class="dash-col"><title>${esc(tip.join('\n'))}</title>${hit}${parts.join('')}</g>`;
    });
    const axis = dayAxis(days, i => x(i) + barW / 2, H);
    const keys = series.map((s, n) => ({ slot: slotFor(s.key, n), label: nameFor(s.key), value: s.total }));
    return svgOpen(label) + grid(max, plotH) + bars.join('') + axis + '</svg>' + legend(keys);
  }

  function polyline(values, x, y, slot) {
    const points = values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ');
    return `<polyline class="dash-line ${slot}" points="${points}"/>`;
  }

  function flowChart(flow) {
    const days = flow.days || [];
    if (!days.length) return '<p class="dash-empty">No tickets yet.</p>';
    const max = niceMax(Math.max(...flow.created, ...flow.done));
    const plotW = W - PAD.left - PAD.right;
    const plotH = H - PAD.top - PAD.bottom;
    const step = plotW / Math.max(1, days.length - 1);
    const x = i => PAD.left + i * step;
    const y = v => PAD.top + plotH - (v / max) * plotH;
    const hits = days.map((day, i) => `<g><title>${esc(`${day}: created ${flow.created[i]}, done ${flow.done[i]}`)}</title>` +
      `<rect class="dash-hit" x="${x(i) - step / 2}" y="${PAD.top}" width="${step}" height="${plotH}"/></g>`);
    const lines = polyline(flow.created, x, y, 's1') + polyline(flow.done, x, y, 's6');
    const created = flow.created.reduce((a, b) => a + b, 0);
    const done = flow.done.reduce((a, b) => a + b, 0);
    const trend = flow.net > 0 ? `Backlog grew by ${flow.net}` : flow.net < 0 ? `Backlog shrank by ${-flow.net}` : 'Backlog held steady';
    return `<p class="dash-note">${trend} over 30 days.</p>` + svgOpen('Created versus done per day') + grid(max, plotH) + lines +
      hits.join('') + dayAxis(days, x, H) + '</svg>' +
      legend([{ slot: 's1', label: 'Created', value: created }, { slot: 's6', label: 'Done', value: done }]);
  }

  function cycleChart(cycle) {
    const weeks = cycle.weeks || [];
    const measured = weeks.filter(w => w.count);
    if (!measured.length) return '<p class="dash-empty">No claimed tickets finished in the last 12 weeks.</p>';
    const hours = s => (s === null ? null : s / 3600);
    const max = niceMax(Math.max(...measured.map(w => hours(w.p90_seconds))));
    const plotW = W - PAD.left - PAD.right;
    const plotH = H - PAD.top - PAD.bottom;
    const step = plotW / Math.max(1, weeks.length - 1);
    const x = i => PAD.left + i * step;
    const y = v => PAD.top + plotH - (v / max) * plotH;
    const marks = [];
    [['p90_seconds', 's2'], ['median_seconds', 's1']].forEach(([field, slot]) => {
      const points = weeks.map((w, i) => [i, hours(w[field])]).filter(p => p[1] !== null);
      if (points.length > 1) marks.push(`<polyline class="dash-line ${slot}" points="${points.map(p => `${x(p[0])},${y(p[1])}`).join(' ')}"/>`);
      points.forEach(p => marks.push(`<circle class="dash-dot ${slot}" cx="${x(p[0])}" cy="${y(p[1])}" r="3"/>`));
    });
    const hits = weeks.map((w, i) => `<g><title>${esc(`Week of ${w.start}: ${w.count} done, median ${duration(w.median_seconds)}, ` +
      `p90 ${duration(w.p90_seconds)}`)}</title><rect class="dash-hit" x="${x(i) - step / 2}" y="${PAD.top}" width="${step}" height="${plotH}"/></g>`);
    const axis = dayAxis(weeks.map(w => w.start), x, H);
    const last = measured[measured.length - 1];
    const lineChart = `<p class="dash-note">Claim to done, hours. Latest week: median ${duration(last.median_seconds)}, ` +
      `p90 ${duration(last.p90_seconds)}.</p>` + svgOpen('Cycle time per week in hours') + grid(max, plotH) + marks.join('') +
      hits.join('') + axis + '</svg>' + legend([{ slot: 's1', label: 'Median' }, { slot: 's2', label: 'p90' }]);
    return lineChart + distribution(cycle.distribution || []);
  }

  // The page CSP forbids inline style attributes, so bar lengths are SVG geometry.
  function hbar(share, slot) {
    const width = Math.max(0, Math.min(100, 100 * share)).toFixed(1);
    return '<svg class="dash-bar-track" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true">' +
      `<rect class="dash-track" width="100" height="8" rx="4"/><rect class="dash-bar ${slot}" width="${width}" height="8" rx="4"/></svg>`;
  }

  function distribution(buckets) {
    const max = Math.max(1, ...buckets.map(b => b.count));
    const rows = buckets.map(b => `<li><span class="dash-bar-label">${esc(b.label)}</span>` +
      hbar(b.count / max, 's1') +
      `<b>${b.count}</b></li>`);
    return `<h3 class="dash-subhead">Distribution</h3><ul class="dash-bars">${rows.join('')}</ul>`;
  }

  function wipTiles(wip) {
    const counts = wip.counts || {};
    const owners = wip.blocked_by_owner || {};
    const tiles = WIP.map(([state, label]) => {
      const extra = state === 'blocked' && counts.blocked
        ? `<span class="dash-tile-sub">${owners.user || 0} on you · ${owners.agent || 0} on agents · ${owners.other || 0} other</span>`
        : '';
      return `<a class="dash-tile" href="/?status=${state}" data-state="${state}"><span class="dash-tile-label">${label}</span>` +
        `<span class="dash-tile-value">${counts[state] || 0}</span>${extra}</a>`;
    });
    return `<div class="dash-tiles">${tiles.join('')}</div>`;
  }

  function projectBars(items) {
    if (!items.length) return '<p class="dash-empty">No project moved this week.</p>';
    const top = items.slice(0, 10);
    const max = Math.max(1, ...top.map(p => p.done));
    const rows = top.map(p => `<li><a class="dash-bar-label" href="/?project=${encodeURIComponent(p.project_id)}">${esc(p.name)}</a>` +
      hbar(p.done / max, 's6') +
      `<b title="${p.events} events">${p.done}</b></li>`);
    return '<p class="dash-note">Tickets done in the last 7 days; hover a count for all activity.</p>' +
      `<ul class="dash-bars">${rows.join('')}</ul>`;
  }

  function heatLevel(count) {
    let level = 0;
    HEAT_LEVELS.forEach((floor, i) => {
      if (count >= floor && count > 0) level = i;
    });
    return level;
  }

  function heatmap(map) {
    const counts = map.counts || [];
    if (!counts.some(Boolean)) return '<p class="dash-empty">No tickets done in the last six months.</p>';
    const start = new Date(map.start + 'T00:00:00Z');
    const lead = start.getUTCDay();
    const cell = 12;
    const columns = Math.ceil((counts.length + lead) / 7);
    const width = columns * cell + 2;
    const cells = counts.map((count, i) => {
      const slot = i + lead;
      const day = new Date(start.getTime() + i * 86400000).toISOString().slice(0, 10);
      return `<rect class="dash-heat h${heatLevel(count)}" x="${Math.floor(slot / 7) * cell + 1}" y="${(slot % 7) * cell + 1}" ` +
        `width="${cell - 2}" height="${cell - 2}" rx="2"><title>${day}: ${count} done</title></rect>`;
    });
    const total = counts.reduce((a, b) => a + b, 0);
    return `<p class="dash-note">${total} tickets done since ${map.start}.</p>` +
      `<svg class="dash-svg dash-heatmap" viewBox="0 0 ${width} ${7 * cell + 2}" role="img" aria-label="Tickets done per day">` +
      cells.join('') + '</svg>';
  }

  // BENCH-153: burndown projections, progress totals and fun stats.
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  function shortDate(day) {
    if (!day) return '';
    const [, month, date] = day.split('-').map(Number);
    return `${MONTHS[month - 1]} ${date}`;
  }

  function plural(count, word) {
    return `${count} ${word}${count === 1 ? '' : 's'}`;
  }

  function points(value) {
    return `${Number.isInteger(value) ? value : value.toFixed(1)} pts`;
  }

  // BENCH-164: one headline day count and date per queue; the later, safer date goes in the small print.
  function headline(queue) {
    if (queue.days === null || queue.days === undefined) return 'More than a year';
    const days = queue.days === 1 ? 'about 1 day' : `about ${queue.days} days`;
    return queue.date ? `${days}, ${shortDate(queue.date)}` : days;
  }

  function perDay(value) {
    return Number.isInteger(value) ? String(value) : value.toFixed(1);
  }

  function queueSize(queue) {
    const estimated = queue.estimated ? ` · ${queue.estimated} sized by estimate` : '';
    return `${plural(queue.tickets, 'ticket')} · ${points(queue.points)}${estimated}`;
  }

  const QUEUE_EMPTY = {
    urgent: 'No P0 or P1 work is ready.',
    ready: 'The ready queue is empty.',
    blocked: 'Nothing is blocked.',
    all: 'No work agents can start.',
  };

  function queueCard(title, queue, key, extra) {
    const value = text => `<span class="dash-tile-value">${text}</span>`;
    const sub = text => `<span class="dash-tile-sub">${text}</span>`;
    let body;
    if (!queue || queue.state === 'empty') {
      body = value('Nothing left') + sub(QUEUE_EMPTY[key]);
    } else if (queue.state === 'no_history') {
      body = value('–') + sub(esc(queueSize(queue))) +
        sub('No finished work in recent history yet, so there is no speed to project from.');
    } else if (queue.state === 'growing') {
      body = value('Growing') + sub(esc(queueSize(queue))) +
        sub(`New work arrives faster than it is finished: ${perDay(queue.arrivals_per_day)} pts a day in, ` +
          `${perDay(queue.points_per_day)} done.`);
    } else {
      const safe = queue.safe_date && queue.safe_date !== queue.date
        ? sub(`Later, safer date: ${shortDate(queue.safe_date)}.`)
        : queue.safe_days === null ? sub('The safer date is more than a year out.') : '';
      body = value(headline(queue)) + sub(esc(queueSize(queue))) + safe;
    }
    return `<div class="dash-tile dash-forecast"><span class="dash-tile-label">${title}</span>${body}${extra || ''}</div>`;
  }

  function blockedSplit(queues) {
    const rows = [['blocked_user', 'Waiting on you'], ['blocked_other', 'Waiting on anything else']].map(([key, label]) => {
      const queue = queues[key] || {};
      return `<li>${label}: <b>${plural(queue.tickets || 0, 'ticket')}</b>${queue.tickets ? ` · ${points(queue.points)}` : ''}</li>`;
    });
    return `<ul class="dash-split">${rows.join('')}</ul>`;
  }

  function offBy(error) {
    if (error === null || error === undefined) return 'not measured yet (too little finished history)';
    const days = Math.round(error);
    return days ? `usually off by about ${plural(days, 'day')}` : 'usually right to the day';
  }

  function method(data) {
    const speed = data.speed || {};
    const m = data.method || {};
    const queues = data.queues || {};
    const excluded = m.excluded || {};
    const left = Object.entries(excluded).filter(([, count]) => count).map(([key, count]) => `${count} ${key}`);
    const items = [
      `Headline: the middle result of ${m.runs} simulated futures that replay real past days, drawn so a day
        ${m.half_life_days} days older counts half. The later, safer date is the 85% result.`,
      `Checked against the last ${m.replay_days} days, forecasting each day from what was known then:
        P0 and P1 work ${offBy((queues.urgent || {}).error_days)}; P0–P2 work ${offBy((queues.ready || {}).error_days)}.`,
      'Which work: Urgent is ready P0 and P1. Ready is ready P0–P2. Everything agents can start adds blocked P0–P2 ' +
        'work that is not waiting on a person or a later check-again date. P3 is in none of them.',
      `Size: each ticket's complexity points (1–10). Without one, the median of finished tickets in the same project,
        then of all finished tickets. ${plural(m.estimated_open || 0, 'open ticket')} sized this way.`,
      `Speed: ${points(speed.points_per_day || 0)} a day over ${plural(speed.history_days || 0, 'past day')}
        (up to ${m.history_days}), idle days included; ${speed.active_days || 0} had finished work.
        New P0–P2 work: ${points(speed.arrivals_per_day || 0)} a day. When it arrives as fast as work is finished,
        no date is shown.`,
      'Also tried: capping one-off record days, sizes learned from similar finished tickets (project, work type, ' +
        'priority), speed from the same priorities only, and counting only work agents can start. None was more ' +
        'accurate on the 30-day replay they were checked on, so this method stays.',
      'Not counted toward speed: cancelled tickets, retroactive closes, bulk closes (' +
        `${m.bulk_size}+ unclaimed closes, each within ${m.bulk_minutes} minutes of the last) and umbrella tickets with subtickets` +
        (left.length ? ` (here: ${left.join(', ')})` : '') + '. They still count in the totals below.',
      m.inactive_projects_left_out ? 'Paused and archived projects are left out of the queues.' : '',
      'Usage: Workbench records no token, cost or usage-limit data, so limits are not modelled; days they cost show up as idle days.',
    ];
    return '<details class="dash-method"><summary>How this is worked out</summary><ul>' +
      items.filter(Boolean).map(item => `<li>${esc(item.replace(/\s+/g, ' '))}</li>`).join('') + '</ul></details>';
  }

  function leftOut(left) {
    const waiting = [left.person ? `${left.person} waiting on you` : '', left.date ? `${left.date} waiting for a later date` : '']
      .filter(Boolean);
    const parts = [
      left.p3 ? `Left out of every queue: ${plural(left.p3, 'P3 ticket')} (wanted, not now).` : '',
      waiting.length ? `Not work agents can start: ${waiting.join(', ')}.` : '',
    ].filter(Boolean);
    return parts.length ? `<p class="dash-note">${parts.join(' ')}</p>` : '';
  }

  function forecast(data) {
    const queues = data.queues;
    if (!queues) return '<p class="dash-empty">No projection yet.</p>';
    const speed = data.speed || {};
    const note = `<p class="dash-note">Days of work left at the recent speed of ${points(speed.points_per_day || 0)} a day.</p>`;
    return note + '<div class="dash-tiles dash-tiles-4 dash-forecasts">' +
      queueCard('Urgent: P0 and P1 ready', queues.urgent, 'urgent') +
      queueCard('Ready queue', queues.ready, 'ready') +
      queueCard('Blocked queue, if unblocked', queues.blocked, 'blocked', blockedSplit(queues)) +
      queueCard('Everything agents can start', queues.all, 'all') +
      '</div>' + leftOut(data.left_out || {}) + method(data);
  }

  const PERIOD_LABELS = {
    today: ['Today', 'yesterday'],
    week: ['Last 7 days', 'the 7 before'],
    month: ['Last 30 days', 'the 30 before'],
    all: ['All time', '30 days ago'],
  };

  function change(now, before, period) {
    if (period === 'all') return now - before ? `+${now - before} in 30 days` : 'none in 30 days';
    const diff = now - before;
    const arrow = diff > 0 ? '▲' : diff < 0 ? '▼' : '=';
    return `${arrow} ${Math.abs(diff)} vs ${PERIOD_LABELS[period][1]} (${before})`;
  }

  function doneTiles(periods) {
    if (!periods || !periods.length) return '<p class="dash-empty">Nothing finished yet.</p>';
    const tiles = periods.map(p => `<div class="dash-tile"><span class="dash-tile-label">${PERIOD_LABELS[p.key][0]}</span>` +
      `<span class="dash-tile-value">${p.tickets}</span><span class="dash-tile-sub">${plural(p.tickets, 'ticket')} · ${points(p.points)}</span>` +
      `<span class="dash-tile-sub dash-change">${change(p.tickets, p.previous_tickets, p.key)}</span></div>`);
    return `<div class="dash-tiles dash-tiles-4">${tiles.join('')}</div>`;
  }

  function taskLink(id, title) {
    return id ? `<a href="/#${encodeURIComponent(id)}">${esc(title || id)}</a>` : esc(title || '');
  }

  function hourLabel(hour) {
    return `${String(hour).padStart(2, '0')}:00–${String((hour + 1) % 24).padStart(2, '0')}:00`;
  }

  const FUN = {
    best_day: s => ['Best day ever', plural(s.value, 'ticket'), `${shortDate(s.detail)} · ${points(s.points)}`],
    streak: s => ['Longest streak', plural(s.value, 'day'), `Current streak: ${plural(s.current, 'day')}`],
    peak_hour: s => ['Peak finishing hour', hourLabel(s.value), `${plural(s.tickets, 'ticket')}, ${Math.round(s.share * 100)}% of all`],
    fastest: s => ['Fastest ticket', duration(s.value), taskLink(s.task_id, s.detail), true],
    slowest: s => ['Slowest ticket', duration(s.value), taskLink(s.task_id, s.detail), true],
    oldest_open: s => ['Oldest open ticket', plural(s.value, 'day'), taskLink(s.task_id, s.detail), true],
    busiest_agent: s => ['Busiest agent this week', s.detail, plural(s.value, 'ticket') + ' finished'],
    hot_project: s => ['Project on a hot streak', s.detail, `${plural(s.value, 'day')} in a row with a finished ticket`],
    night_points: s => ['While you were asleep', points(s.value), `${plural(s.tickets, 'ticket')} finished 00:00–07:00 in 30 days`],
    next_milestone: s => ['Next milestone', `${s.value} tickets`, `${s.remaining} to go` + (s.detail ? ` · around ${shortDate(s.detail)}` : '')],
    most_blocked: s => ['Blocked most often', `${s.value} times`, taskLink(s.task_id, s.detail), true],
  };

  function funStats(items, nameFor) {
    const known = (items || []).filter(s => FUN[s.key]);
    if (!known.length) return '<p class="dash-empty">Fun stats appear once tickets are finished.</p>';
    const rows = known.map(s => {
      const item = s.key === 'hot_project' ? { ...s, detail: nameFor(s.detail) } : s;
      const [label, value, detail, safe] = FUN[s.key](item);
      return `<li><span class="dash-tile-label">${label}</span><b>${esc(value)}</b>` +
        `<span class="dash-tile-sub">${safe ? detail : esc(detail)}</span></li>`;
    });
    return `<ul class="dash-fun">${rows.join('')}</ul>`;
  }

  function panel(title, body, wide) {
    return `<section class="dash-panel${wide ? ' wide' : ''}"><h2>${esc(title)}</h2>${body}</section>`;
  }

  // data: the /api/dashboard body; projectName(id) -> display name.
  function render(data, projectName) {
    const name = key => (key === 'other' ? 'Other' : projectName(key));
    const agentName = key => (key === 'other' ? 'Other' : key);
    const burndown = data.burndown || {};
    return '<div class="dash-grid">' +
      panel('Work in progress', wipTiles(data.wip || {}), true) +
      panel('Work left', forecast(burndown), true) +
      panel('Done so far', doneTiles(burndown.done), true) +
      panel('Throughput · done per day', stackedBars(data.throughput || {}, 'Tickets done per day by project', name)) +
      panel('Created vs done', flowChart(data.flow || {})) +
      panel('Cycle time', cycleChart(data.cycle_time || {})) +
      panel('Projects this week', projectBars(data.projects || [])) +
      panel('Agent runs per day', stackedBars(data.agents || {}, 'Agent runs per day', agentName)) +
      panel('Done over six months', heatmap(data.heatmap || {})) +
      panel('Fun stats', funStats(burndown.fun, name), true) +
      '</div>';
  }

  const api = { render, duration, niceMax, heatLevel, headline };
  root.WorkbenchDashboard = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
