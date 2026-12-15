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

  function panel(title, body, wide) {
    return `<section class="dash-panel${wide ? ' wide' : ''}"><h2>${esc(title)}</h2>${body}</section>`;
  }

  // data: the /api/dashboard body; projectName(id) -> display name.
  function render(data, projectName) {
    const name = key => (key === 'other' ? 'Other' : projectName(key));
    const agentName = key => (key === 'other' ? 'Other' : key);
    return '<div class="dash-grid">' +
      panel('Work in progress', wipTiles(data.wip || {}), true) +
      panel('Throughput · done per day', stackedBars(data.throughput || {}, 'Tickets done per day by project', name)) +
      panel('Created vs done', flowChart(data.flow || {})) +
      panel('Cycle time', cycleChart(data.cycle_time || {})) +
      panel('Projects this week', projectBars(data.projects || [])) +
      panel('Agent runs per day', stackedBars(data.agents || {}, 'Agent runs per day', agentName)) +
      panel('Done over six months', heatmap(data.heatmap || {})) +
      '</div>';
  }

  const api = { render, duration, niceMax, heatLevel };
  root.WorkbenchDashboard = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
