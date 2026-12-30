'use strict';
(function (root) {
  const W = 360;
  const H = 150;
  const MINI_H = 84;
  const PAD = { top: 10, right: 6, bottom: 20, left: 30 };
  const SERIES_SLOTS = 7;
  const WIP = [
    ['in_progress', 'In progress'],
    ['waiting_for_results', 'Waiting for results'],
    ['blocked', 'Blocked'],
    ['review', 'In review'],
    ['ready', 'Ready'],
    ['needs_spec', 'Needs spec'],
  ];
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const AGENT_NAMES = { bullpen: 'Bullpen', 'claude-mac': 'Claude on the Mac', codex: 'Codex', claude: 'Claude', other: 'Other' };
  const AGENT_ORDER = ['bullpen', 'claude-mac', 'codex', 'claude'];
  const TAP_HINT = 'Point at or tap a day to see its numbers.';

  function esc(value) {
    const map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
    return String(value).replace(/[&<>"']/g, ch => map[ch]);
  }

  function scale(value, whole = true) {
    if (!(value > 0)) return { max: 1, step: 1 };
    const raw = value / 4;
    const magnitude = Math.pow(10, Math.floor(Math.log10(raw)));
    let step = [1, 2, 5, 10].map(f => f * magnitude).find(s => s >= raw * (1 - 1e-9));
    if (whole) step = Math.max(1, step);
    return { max: Math.ceil(value / step - 1e-9) * step, step };
  }

  function number(value) {
    return String(Number(value.toFixed(2)));
  }

  function shortDate(day) {
    if (!day) return '';
    const [, month, date] = day.split('-').map(Number);
    return `${MONTHS[month - 1]} ${date}`;
  }

  function duration(seconds) {
    if (seconds === null || seconds === undefined) return '–';
    if (seconds < 3600) return Math.max(1, Math.round(seconds / 60)) + 'm';
    if (seconds < 86400) return (seconds / 3600).toFixed(seconds < 36000 ? 1 : 0) + 'h';
    return (seconds / 86400).toFixed(1) + 'd';
  }

  function ordered(series, first = []) {
    const rank = key => (key === 'other' ? Infinity : first.includes(key) ? first.indexOf(key) - first.length : 0);
    return [...series].sort((a, b) => rank(a.key) - rank(b.key) || String(a.key).localeCompare(String(b.key)));
  }

  function slotFor(index, key) {
    return key === 'other' ? 'other' : 's' + ((index % SERIES_SLOTS) + 1);
  }

  function svgOpen(label, height) {
    return `<svg class="dash-svg" viewBox="0 0 ${W} ${height || H}" role="img" aria-label="${esc(label)}">`;
  }

  function grid(sc, plotH, unit = '') {
    const lines = [];
    for (let v = 0; v <= sc.max + sc.step / 1000; v += sc.step) {
      const y = PAD.top + plotH - (v / sc.max) * plotH;
      lines.push(`<line class="dash-grid" x1="${PAD.left}" x2="${W - PAD.right}" y1="${y}" y2="${y}"/>` +
        `<text class="dash-axis" x="${PAD.left - 4}" y="${y + 3}" text-anchor="end">${number(v)}${v ? unit : ''}</text>`);
    }
    return lines.join('');
  }

  function dayAxis(days, x, height) {
    const picks = [...new Set([0, Math.floor((days.length - 1) / 2), days.length - 1])];
    const anchors = picks.length === 3 ? ['start', 'middle', 'end'] : ['start', 'end'];
    return picks.map((i, n) => `<text class="dash-axis" x="${x(i)}" y="${height - 6}" text-anchor="${anchors[n]}">${shortDate(days[i])}</text>`).join('');
  }

  function legend(items) {
    const rows = items.map(item => `<li><span class="dash-swatch ${item.slot}"></span>${esc(item.label)}` +
      (item.value === undefined ? '' : ` <b>${esc(item.value)}</b>`) + '</li>');
    return `<ul class="dash-legend">${rows.join('')}</ul>`;
  }

  function readout(hint) {
    return `<p class="dash-readout" aria-live="polite">${esc(hint || TAP_HINT)}</p>`;
  }

  function hit(x, width, plotH) {
    const from = Math.max(PAD.left, x);
    const to = Math.min(W - PAD.right, x + width);
    return `<rect class="dash-hit" x="${from}" y="${PAD.top}" width="${to - from}" height="${plotH}"/>`;
  }

  function stackedBars(chart, label, nameFor, first) {
    const days = chart.days || [];
    const series = ordered(chart.series || [], first);
    if (!days.length || !series.some(s => s.total)) return '<p class="dash-empty">Nothing in the last 30 days.</p>';
    const totals = days.map((_, i) => series.reduce((sum, s) => sum + s.counts[i], 0));
    const sc = scale(Math.max(...totals));
    const plotW = W - PAD.left - PAD.right;
    const plotH = H - PAD.top - PAD.bottom;
    const step = plotW / days.length;
    const barW = Math.max(2, step - 2);
    const x = i => PAD.left + i * step + (step - barW) / 2;
    const bars = days.map((day, i) => {
      let base = PAD.top + plotH;
      const parts = [];
      const tip = [`${shortDate(day)}: ${totals[i]}`];
      series.forEach((s, n) => {
        const count = s.counts[i];
        if (!count) return;
        const h = (count / sc.max) * plotH;
        base -= h;
        parts.push(`<rect class="dash-fill ${slotFor(n, s.key)}" x="${x(i)}" y="${base}" width="${barW}" height="${h}" rx="1.5"/>`);
        tip.push(`${nameFor(s.key)} ${count}`);
      });
      return `<g class="dash-col" data-tip="${esc(tip.join(' · '))}">${hit(PAD.left + i * step, step, plotH)}${parts.join('')}</g>`;
    });
    const axis = dayAxis(days, i => x(i) + barW / 2, H);
    const keys = series.map((s, n) => ({ slot: slotFor(n, s.key), label: nameFor(s.key), value: s.total }));
    return svgOpen(label) + grid(sc, plotH) + bars.join('') + axis + '</svg>' + legend(keys) + readout();
  }

  function polyline(values, x, y, slot) {
    const points = values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ');
    return `<polyline class="dash-line ${slot}" points="${points}"/>`;
  }

  function flowChart(flow) {
    const days = flow.days || [];
    if (!days.length) return '<p class="dash-empty">No tickets yet.</p>';
    const sc = scale(Math.max(...flow.created, ...flow.done));
    const plotW = W - PAD.left - PAD.right;
    const plotH = H - PAD.top - PAD.bottom;
    const step = plotW / Math.max(1, days.length - 1);
    const x = i => PAD.left + i * step;
    const y = v => PAD.top + plotH - (v / sc.max) * plotH;
    const hits = days.map((day, i) => {
      const tip = `${shortDate(day)}: created ${flow.created[i]}, done ${flow.done[i]}`;
      return `<g class="dash-col" data-tip="${esc(tip)}">${hit(x(i) - step / 2, step, plotH)}</g>`;
    });
    const lines = polyline(flow.created, x, y, 'ink2') + polyline(flow.done, x, y, 'ink');
    const created = flow.created.reduce((a, b) => a + b, 0);
    const done = flow.done.reduce((a, b) => a + b, 0);
    const trend = flow.net > 0 ? `Backlog grew by ${flow.net}` : flow.net < 0 ? `Backlog shrank by ${-flow.net}` : 'Backlog held steady';
    return `<p class="dash-note">${trend} over 30 days.</p>` + svgOpen('Created versus done per day') + grid(sc, plotH) +
      hits.join('') + lines + dayAxis(days, x, H) + '</svg>' +
      legend([{ slot: 'ink2', label: 'Created', value: created }, { slot: 'ink', label: 'Done', value: done }]) + readout();
  }

  function unitFor(seconds) {
    if (seconds < 7200) return [60, 'm'];
    if (seconds < 3 * 86400) return [3600, 'h'];
    return [86400, 'd'];
  }

  function cycleMini(weeks, field, title, tips) {
    const values = weeks.map(w => w[field]).filter(v => v !== null && v !== undefined);
    const [unit, suffix] = unitFor(Math.max(...values));
    const sc = scale(Math.max(...values) / unit, false);
    const plotW = W - PAD.left - PAD.right;
    const plotH = MINI_H - PAD.top - PAD.bottom;
    const step = plotW / Math.max(1, weeks.length - 1);
    const x = i => PAD.left + i * step;
    const y = v => PAD.top + plotH - (v / unit / sc.max) * plotH;
    const points = weeks.map((w, i) => [i, w[field]]).filter(p => p[1] !== null && p[1] !== undefined);
    const marks = [];
    if (points.length > 1) marks.push(`<polyline class="dash-line ink" points="${points.map(p => `${x(p[0])},${y(p[1])}`).join(' ')}"/>`);
    points.forEach(p => marks.push(`<circle class="dash-dot ink" cx="${x(p[0])}" cy="${y(p[1])}" r="3"/>`));
    const hits = weeks.map((w, i) => `<g class="dash-col" data-tip="${esc(tips[i])}">${hit(x(i) - step / 2, step, plotH)}</g>`);
    return `<h3 class="dash-subhead">${esc(title)}</h3>` + svgOpen(`${title}, per week`, MINI_H) + grid(sc, plotH, suffix) +
      hits.join('') + marks.join('') + dayAxis(weeks.map(w => w.start), x, MINI_H) + '</svg>';
  }

  function cycleChart(cycle) {
    const weeks = cycle.weeks || [];
    const measured = weeks.filter(w => w.count);
    if (!measured.length) return '<p class="dash-empty">No claimed tickets finished in the last 12 weeks.</p>';
    const tips = weeks.map(w => `Week of ${shortDate(w.start)}: ${w.count} done` +
      (w.count ? `, typical ${duration(w.median_seconds)}, slowest 10% ${duration(w.p90_seconds)}` : ''));
    const last = measured[measured.length - 1];
    return `<p class="dash-note">Claim to done, per week. Latest week: typical ${duration(last.median_seconds)}, ` +
      `slowest 10% ${duration(last.p90_seconds)}.</p>` +
      cycleMini(weeks, 'median_seconds', 'Typical ticket (half take longer)', tips) +
      cycleMini(weeks, 'p90_seconds', 'Slowest 10% take at least', tips) + readout('Point at or tap a week to see its numbers.');
  }

  function hbar(share) {
    const width = Math.max(0, Math.min(100, 100 * share)).toFixed(1);
    return '<svg class="dash-bar-track" height="8" aria-hidden="true">' +
      `<rect class="dash-track" width="100%" height="8" rx="4"/><rect class="dash-bar ink" width="${width}%" height="8" rx="4"/></svg>`;
  }

  function distribution(cycle) {
    const buckets = cycle.distribution || [];
    if (!buckets.some(b => b.count)) return '<p class="dash-empty">No claimed tickets finished in the last 12 weeks.</p>';
    const max = Math.max(1, ...buckets.map(b => b.count));
    const rows = buckets.map(b => `<li><span class="dash-bar-label">${esc(b.label)}</span>` + hbar(b.count / max) + `<b>${b.count}</b></li>`);
    return '<p class="dash-note">Claim to done, tickets finished in the last 12 weeks.</p>' +
      `<ul class="dash-bars">${rows.join('')}</ul>`;
  }

  function wipTiles(wip, projectId) {
    const scope = projectId ? `project=${encodeURIComponent(projectId)}&amp;` : '';
    const counts = wip.counts || {};
    const owners = wip.blocked_by_owner || {};
    const shipping = owners.release ? ` · ${owners.release} waiting for a release` : '';
    const tiles = WIP.map(([state, label]) => {
      const extra = state === 'blocked' && counts.blocked
        ? `<span class="dash-tile-sub">${owners.user || 0} on you · ${owners.agent || 0} on agents · ${owners.other || 0} other${shipping}</span>`
        : '';
      return `<a class="dash-tile" href="/?${scope}status=${state}" data-state="${state}"><span class="dash-tile-label">${label}</span>` +
        `<span class="dash-tile-value">${counts[state] || 0}</span>${extra}</a>`;
    });
    return `<div class="dash-tiles">${tiles.join('')}</div>`;
  }

  function projectBars(items) {
    if (!items.length) return '<p class="dash-empty">No project moved this week.</p>';
    const top = items.slice(0, 10);
    const max = Math.max(1, ...top.map(p => p.done));
    const rows = top.map(p => {
      const tip = `${p.name}: ${plural(p.done, 'ticket')} done, ${plural(p.events, 'event')} this week`;
      return `<li data-tip="${esc(tip)}"><a class="dash-bar-label" href="/?project=${encodeURIComponent(p.project_id)}">${esc(p.name)}</a>` +
        hbar(p.done / max) + `<b>${p.done}</b></li>`;
    });
    return '<p class="dash-note">Tickets done in the last 7 days.</p>' +
      `<ul class="dash-bars">${rows.join('')}</ul>` + readout('Point at or tap a project to see all its activity.');
  }

  function heatSteps(counts) {
    const active = counts.filter(c => c > 0).sort((a, b) => a - b);
    if (!active.length) return [{ level: 0, from: 0, to: 0 }];
    const top = active[active.length - 1];
    const cuts = [];
    [0.25, 0.5, 0.75].forEach(f => {
      const cut = active[Math.max(0, Math.ceil(f * active.length) - 1)];
      if (cut < top && cut > (cuts[cuts.length - 1] || 0)) cuts.push(cut);
    });
    cuts.push(top);
    const steps = [{ level: 0, from: 0, to: 0 }];
    cuts.forEach((cut, i) => steps.push({ level: Math.round(((i + 1) * 4) / cuts.length), from: (i ? cuts[i - 1] : 0) + 1, to: cut }));
    return steps;
  }

  function heatLevel(steps, count) {
    return steps.find(step => count <= step.to).level;
  }

  function heatKey(steps) {
    const items = steps.map(step => `<li><span class="dash-swatch h${step.level}"></span>` +
      `${step.from === step.to ? step.to : `${step.from}–${step.to}`}</li>`);
    return `<ul class="dash-legend dash-heat-key" aria-label="Tickets done per day, by shade"><li>Less</li>${items.join('')}<li>More</li></ul>`;
  }

  function heatmap(map) {
    const counts = map.counts || [];
    if (!counts.some(Boolean)) return '<p class="dash-empty">No tickets done in the last six months.</p>';
    const steps = heatSteps(counts);
    const start = new Date(map.start + 'T00:00:00Z');
    const lead = start.getUTCDay();
    const cell = 12;
    const left = 24;
    const top = 14;
    const columns = Math.ceil((counts.length + lead) / 7);
    const dayOf = i => new Date(start.getTime() + i * 86400000);
    const cells = counts.map((count, i) => {
      const slot = i + lead;
      const date = dayOf(i);
      const tip = `${WEEKDAYS[date.getUTCDay()]} ${shortDate(date.toISOString().slice(0, 10))}: ${plural(count, 'ticket')} done`;
      return `<rect class="dash-heat h${heatLevel(steps, count)}" x="${left + Math.floor(slot / 7) * cell + 1}" ` +
        `y="${top + (slot % 7) * cell + 1}" width="${cell - 2}" height="${cell - 2}" rx="2" data-tip="${esc(tip)}"/>`;
    });
    const starts = counts.map((_, i) => i).filter(i => dayOf(i).getUTCDate() === 1).map(i => [Math.floor((i + lead) / 7), dayOf(i)]);
    if (!starts.length || starts[0][0] >= 3) starts.unshift([0, start]);
    const months = starts.map(([column, date]) => `<text class="dash-axis" x="${left + column * cell + 1}" y="${top - 4}">` +
      `${MONTHS[date.getUTCMonth()]}</text>`);
    const weekdays = [1, 3, 5].map(row => `<text class="dash-axis" x="${left - 4}" y="${top + row * cell + cell / 2 + 3}" ` +
      `text-anchor="end">${WEEKDAYS[row]}</text>`);
    const total = counts.reduce((a, b) => a + b, 0);
    return `<p class="dash-note">${total} tickets done since ${shortDate(map.start)}.</p>` +
      `<svg class="dash-svg dash-heatmap" viewBox="0 0 ${left + columns * cell + 2} ${top + 7 * cell + 2}" role="img" ` +
      `aria-label="Tickets done per day">${months.join('')}${weekdays.join('')}${cells.join('')}</svg>` +
      heatKey(steps) + readout();
  }

  function attach(root) {
    const show = event => {
      const item = event.target && event.target.closest ? event.target.closest('[data-tip]') : null;
      const panel = item && item.closest('.dash-panel');
      const out = panel && panel.querySelector('.dash-readout');
      if (!out) return;
      out.textContent = item.getAttribute('data-tip');
      const previous = panel.querySelector('.dash-picked');
      if (previous) previous.classList.remove('dash-picked');
      item.classList.add('dash-picked');
    };
    ['pointerover', 'click', 'focusin'].forEach(type => root.addEventListener(type, show));
  }

  function plural(count, word) {
    return `${count} ${word}${count === 1 ? '' : 's'}`;
  }

  const UNIT_WORDS = { complexity: 'pts', usage: 'turns', count: 'tickets' };
  let unitWord = UNIT_WORDS.complexity;

  function points(value) {
    return `${Number.isInteger(value) ? value : value.toFixed(1)} ${unitWord}`;
  }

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
        sub(`New work arrives faster than it is finished: ${points(queue.arrivals_per_day)} a day in, ` +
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

  const SIZES = {
    complexity: "Size: each ticket's complexity points (1–10).",
    usage: 'Size: agent turns recorded on finished tickets; other tickets are their complexity times the turns per ' +
      'complexity point of the finished ones.',
    count: 'Size: every ticket counts as one.',
  };

  function unitChoice(errors) {
    if (!errors || !Object.keys(errors).length) return '';
    const names = { complexity: 'complexity', usage: 'agent usage', count: 'ticket count' };
    const scored = Object.entries(names).map(([key, name]) => errors[key] === null || errors[key] === undefined
      ? `${name} not measured` : `${name} off by ${plural(errors[key], 'day')}`);
    return `Unit: the one with the smallest typical P0–P2 error on the replay (${scored.join(', ')}).`;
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
      SIZES[m.unit] || SIZES.complexity,
      m.unit === 'count' ? '' : `Complexity missing: the median of finished tickets in the same project, then of all
        finished tickets. ${plural(m.estimated_open || 0, 'open ticket')} sized this way.`,
      unitChoice(m.unit_errors),
      `Speed: ${points(speed.points_per_day || 0)} a day over ${plural(speed.history_days || 0, 'past day')}
        (up to ${m.history_days}), idle days included; ${speed.active_days || 0} had finished work.
        New P0–P2 work: ${points(speed.arrivals_per_day || 0)} a day. When it arrives as fast as work is finished,
        no date is shown.`,
      m.outlier_multiple ? `Record days: a day finishing more than ${m.outlier_multiple}× the tickets of the median busy
        day is left out of the speed, so a one-off sprint does not pull every date in.` : '',
      'Also tried: capping record days instead of leaving them out, sizes learned from similar finished tickets (project, work type, ' +
        'priority), speed from the same priorities only, and counting only work agents can start. None was more ' +
        'accurate on the 30-day replay they were checked on, so this method stays.',
      'Not counted toward speed: cancelled tickets, retroactive closes, bulk closes (' +
        `${m.bulk_size}+ unclaimed closes, each within ${m.bulk_minutes} minutes of the last) and umbrella tickets with subtickets` +
        (left.length ? ` (here: ${left.join(', ')})` : '') + '. They still count in the totals below.',
      m.inactive_projects_left_out ? 'Paused and archived projects are left out of the queues.' : '',
      m.usage_tickets ? `Usage: ${plural(m.usage_tickets, 'finished ticket')} with recorded agent turns.`
        : 'Usage: no finished ticket has recorded agent turns yet, so usage is not used; limit days show up as idle days.',
    ];
    return '<details class="dash-method"><summary>How this is worked out</summary><ul>' +
      items.filter(Boolean).map(item => `<li>${esc(item.replace(/\s+/g, ' '))}</li>`).join('') + '</ul></details>';
  }

  function leftOut(left) {
    const waiting = [left.person ? `${left.person} waiting on you` : '', left.date ? `${left.date} waiting for a later date` : '',
      left.release ? `${left.release} waiting for a release` : '']
      .filter(Boolean);
    const parts = [
      left.p3 ? `Left out of every queue: ${plural(left.p3, 'P3 ticket')} (wanted, not now).` : '',
      waiting.length ? `Not work agents can start: ${waiting.join(', ')}.` : '',
    ].filter(Boolean);
    return parts.length ? `<p class="dash-note">${parts.join(' ')}</p>` : '';
  }

  function outlierNote(days, multiple) {
    if (!days || !days.length) return '';
    const list = days.map(day => `${shortDate(day.day)} (${plural(day.tickets, 'ticket')})`).join(', ');
    return ` Left out of that speed as record days, over ${multiple}× a usual busy day: ${esc(list)}.` +
      ' They still count everywhere else on this page.';
  }

  function forecast(data) {
    const queues = data.queues;
    if (!queues) return '<p class="dash-empty">No projection yet.</p>';
    const speed = data.speed || {};
    const note = `<p class="dash-note">Days of work left at the recent speed of ${points(speed.points_per_day || 0)} a day.` +
      `${outlierNote(speed.outlier_days, (data.method || {}).outlier_multiple)}</p>`;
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

  function render(data, projectName) {
    const name = key => (key === 'other' ? 'Other' : projectName(key));
    const agentName = key => AGENT_NAMES[key] || key;
    const burndown = data.burndown || {};
    unitWord = UNIT_WORDS[(burndown.method || {}).unit] || UNIT_WORDS.complexity;
    return '<div class="dash-grid">' +
      panel('Work in progress', wipTiles(data.wip || {}, data.project_id), true) +
      panel('Work left', forecast(burndown), true) +
      panel('Done so far', doneTiles(burndown.done), true) +
      panel('Throughput · done per day', stackedBars(data.throughput || {}, 'Tickets done per day by project', name)) +
      panel('Agent runs per day', stackedBars(data.agents || {}, 'Agent runs per day by agent family', agentName, AGENT_ORDER)) +
      panel('Created vs done', flowChart(data.flow || {})) +
      panel('Cycle time', cycleChart(data.cycle_time || {})) +
      panel('How long tickets take', distribution(data.cycle_time || {})) +
      panel('Projects this week', projectBars(data.projects || [])) +
      panel('Done over six months', heatmap(data.heatmap || {}), true) +
      panel('Fun stats', funStats(burndown.fun, name), true) +
      '</div>';
  }

  const api = { render, attach, duration, scale, heatSteps, headline, shortDate };
  root.WorkbenchDashboard = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
