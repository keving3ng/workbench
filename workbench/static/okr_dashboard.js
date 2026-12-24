const DAILY_INTERVAL_HOURS = 24;
const OVERDUE_INTERVALS = 2;
const SECONDS_PER_HOUR = 3600;
const UNIT_FORMAT = {
  s: (value) => `${Math.round(value)} s`,
  min: (value) => `${value} min`,
  '%': (value) => `${value}%`,
  h: (value) => `${value} h`,
  $: (value) => `~$${value}`,
  count: (value) => `${value}`,
};

function formatValue(entry) {
  if (entry.value === null) return 'No value yet';
  return UNIT_FORMAT[entry.unit] ? UNIT_FORMAT[entry.unit](entry.value) : `${entry.value} ${entry.unit}`;
}

function targetStatus(entry) {
  if (entry.value === null || entry.target === null || !entry.direction) return 'none';
  const meets = entry.direction === 'lower' ? entry.value <= entry.target : entry.value >= entry.target;
  return meets ? 'on' : 'off';
}

function targetText(entry, status) {
  if (entry.target === null || !entry.direction) return 'No target yet';
  if (status === 'none') return 'No value yet';
  const comparison = entry.direction === 'lower' ? 'under' : 'at least';
  return `${status === 'on' ? 'On target' : 'Off target'} · ${comparison} ${entry.target}${entry.unit === '%' ? '%' : ''}`;
}

function ageText(entry) {
  if (entry.age_hours === null) return 'no recording';
  const overdue = entry.age_hours > OVERDUE_INTERVALS * DAILY_INTERVAL_HOURS;
  const text = entry.age_hours < 1 ? 'recorded under 1 h ago' : `recorded ${Math.round(entry.age_hours)} h ago`;
  return overdue ? `${text} · overdue` : text;
}

function groupByCategory(entries) {
  const groups = new Map();
  for (const entry of entries) {
    if (!groups.has(entry.category)) groups.set(entry.category, []);
    groups.get(entry.category).push(entry);
  }
  return groups;
}

function tileElement(entry) {
  const status = targetStatus(entry);
  const overdue = entry.age_hours !== null && entry.age_hours > OVERDUE_INTERVALS * DAILY_INTERVAL_HOURS;
  const tile = document.createElement('div');
  tile.className = `dash-tile${status === 'off' ? ' off' : ''}`;
  tile.innerHTML = `<div class="name"></div><div class="value"></div>`
    + `<div class="status ${status}"></div><div class="age${overdue ? ' overdue' : ''}"></div>`;
  tile.children[0].textContent = entry.title;
  tile.children[1].textContent = formatValue(entry);
  tile.children[2].textContent = targetText(entry, status);
  tile.children[3].textContent = ageText(entry);
  if (entry.ticket) {
    const link = document.createElement('a');
    link.href = `/okr#okr-${entry.ticket.toLowerCase()}`;
    link.textContent = 'Raw row';
    tile.appendChild(link);
  }
  if (entry.metric) {
    tile.appendChild(graphButton(entry, tile));
  } else {
    const none = document.createElement('div');
    none.className = 'age';
    none.textContent = 'No history kept';
    tile.appendChild(none);
  }
  return tile;
}

const GRAPH_RANGES = [7, 30, 90];
const GROUPINGS = ['day', 'week'];
const openGraphs = new Set();
let summaryEntries = [];
const graphState = readGraphState(location.search);

function yesterdayDay() {
  return shiftDay(new Date().toISOString().slice(0, 10), -1);
}

function validCustom(from, to) {
  return isDay(from) && isDay(to) && from <= to ? { from, to } : null;
}

function isDay(text) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(text ?? '')) return false;
  const parsed = Date.parse(`${text}T00:00:00Z`);
  return !Number.isNaN(parsed) && new Date(parsed).toISOString().slice(0, 10) === text;
}

function readGraphState(search) {
  const params = new URLSearchParams(search);
  const days = Number(params.get('days'));
  return {
    days: GRAPH_RANGES.includes(days) ? days : 30,
    custom: validCustom(params.get('from'), params.get('to')),
    grouping: GROUPINGS.includes(params.get('grouping')) ? params.get('grouping') : 'day',
    compare: params.get('compare') === '1',
    endDay: yesterdayDay(),
  };
}

function writeGraphState() {
  const params = new URLSearchParams();
  if (graphState.custom) {
    params.set('from', graphState.custom.from);
    params.set('to', graphState.custom.to);
  } else {
    params.set('days', String(graphState.days));
  }
  params.set('grouping', graphState.grouping);
  if (graphState.compare) params.set('compare', '1');
  history.replaceState(null, '', `?${params}`);
}

function currentSpan() {
  return graphState.custom ?? windowEndingOn(graphState.endDay, graphState.days);
}

function changeGraphs(change) {
  Object.assign(graphState, change);
  writeGraphState();
  syncRangeBar();
  for (const graph of openGraphs) graph.redraw();
}

function graphButton(entry, tile) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'graph-open';
  button.textContent = 'Graph';
  let open = null;
  button.addEventListener('click', () => {
    if (open) {
      open.close();
      open = null;
      button.textContent = 'Graph';
      return;
    }
    open = openGraph(entry, tile);
    button.textContent = 'Hide graph';
  });
  return button;
}

function partEntriesFor(entry) {
  const siblings = summaryEntries.filter((other) => other.metric && other.ticket && other.ticket === entry.ticket);
  return siblings.length ? siblings : [entry];
}

function openGraph(entry, tile) {
  const panel = document.createElement('div');
  panel.className = 'dash-graph';
  const chart = document.createElement('div');
  const note = document.createElement('p');
  note.className = 'muted';
  panel.append(chart, note, legendElement());
  tile.classList.add('has-graph');
  tile.appendChild(panel);
  const graph = { entries: partEntriesFor(entry), dailyByMetric: null, redraw: () => drawGraph(graph, chart, note) };
  openGraphs.add(graph);
  loadHistory(graph, chart);
  return {
    close: () => {
      openGraphs.delete(graph);
      panel.remove();
      tile.classList.remove('has-graph');
    },
  };
}

function legendElement() {
  const legend = document.createElement('p');
  legend.className = 'graph-legend muted';
  legend.textContent = 'Solid lines: recorded values, green for the first part and blue for the second · '
    + 'grey dashed: previous period · dashed red or blue: target · amber: trend';
  return legend;
}

async function loadHistory(graph, chart) {
  chart.textContent = 'Loading…';
  const reports = await Promise.all(graph.entries.map((entry) => (
    WorkbenchConnection.readWorkbench(`/okr/history?metric=${encodeURIComponent(entry.metric)}`)
  )));
  if (reports.some((report) => !report.loaded)) {
    chart.textContent = 'Could not load this graph.';
    return;
  }
  graph.dailyByMetric = reports.map((report) => dailyPoints(report.result));
  graph.redraw();
}

function partFor(entry, daily, span, previousSpan) {
  const points = groupPoints(pointsInWindow(daily, span), graphState.grouping);
  return {
    name: entry.title,
    points,
    previous: graphState.compare ? groupPoints(pointsInWindow(daily, previousSpan), graphState.grouping) : null,
    target: entry.target,
    trend: trendline(points, span),
    label: (value) => formatValue({ value, unit: entry.unit }),
  };
}

function drawGraph(graph, chart, note) {
  if (!graph.dailyByMetric) return;
  const span = currentSpan();
  const previousSpan = previousWindowOf(span);
  const parts = graph.entries.map((entry, index) => partFor(entry, graph.dailyByMetric[index], span, previousSpan));
  drawChart(chart, { span, previousSpan, parts });
  const short = parts.filter((part) => part.points.length < TREND_MIN_SAMPLES);
  note.textContent = short.length
    ? `Trendline needs ${TREND_MIN_SAMPLES} or more samples; ${short.map((part) => `${part.name} has ${part.points.length}`).join(', ')}.`
    : '';
}

function rangeButton(days) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = `${days} days`;
  button.dataset.days = String(days);
  button.addEventListener('click', () => {
    document.getElementById('graph-from').value = '';
    document.getElementById('graph-to').value = '';
    changeGraphs({ days, custom: null });
  });
  return button;
}

function labelled(text, control) {
  const label = document.createElement('label');
  label.append(`${text} `, control);
  return label;
}

function dateInput(name) {
  const input = document.createElement('input');
  input.type = 'date';
  input.id = `graph-${name}`;
  return input;
}

function buildRangeBar() {
  const bar = document.getElementById('graph-bar');
  for (const days of GRAPH_RANGES) bar.appendChild(rangeButton(days));
  const from = dateInput('from');
  const to = dateInput('to');
  const applyCustom = () => {
    const custom = validCustom(from.value, to.value);
    if (custom) changeGraphs({ custom });
  };
  from.addEventListener('change', applyCustom);
  to.addEventListener('change', applyCustom);
  const grouping = document.createElement('select');
  grouping.id = 'graph-grouping';
  for (const name of GROUPINGS) {
    const option = document.createElement('option');
    option.value = name;
    option.textContent = name;
    grouping.appendChild(option);
  }
  grouping.addEventListener('change', () => changeGraphs({ grouping: grouping.value }));
  const compare = document.createElement('input');
  compare.type = 'checkbox';
  compare.id = 'graph-compare';
  compare.addEventListener('change', () => changeGraphs({ compare: compare.checked }));
  bar.append(labelled('From', from), labelled('To', to), labelled('Group by', grouping), labelled('Compare previous period', compare));
  const status = document.createElement('p');
  status.id = 'graph-range';
  status.className = 'muted';
  bar.appendChild(status);
  syncRangeBar();
}

function syncRangeBar() {
  const span = currentSpan();
  for (const button of document.querySelectorAll('#graph-bar button[data-days]')) {
    const pressed = !graphState.custom && Number(button.dataset.days) === graphState.days;
    button.setAttribute('aria-pressed', String(pressed));
  }
  document.getElementById('graph-compare').checked = graphState.compare;
  document.getElementById('graph-grouping').value = graphState.grouping;
  if (graphState.custom) {
    document.getElementById('graph-from').value = graphState.custom.from;
    document.getElementById('graph-to').value = graphState.custom.to;
  }
  document.getElementById('graph-range').textContent = `Showing ${span.from} to ${span.to} (${windowLength(span)} days)`;
}

function categorySummary(entries) {
  const off = entries.filter((entry) => targetStatus(entry) === 'off').length;
  return off ? `${off} off target` : 'nothing off target';
}

function categoryElement(category, entries) {
  const details = document.createElement('details');
  details.className = 'dash-category';
  details.open = entries.some((entry) => targetStatus(entry) === 'off');
  const summary = document.createElement('summary');
  summary.textContent = `${category} · ${entries.length} OKRs · ${categorySummary(entries)}`;
  const grid = document.createElement('div');
  grid.className = 'dash-grid';
  for (const entry of entries) grid.appendChild(tileElement(entry));
  details.appendChild(summary);
  details.appendChild(grid);
  return details;
}

function renderDashboard(entries) {
  summaryEntries = entries;
  const host = document.getElementById('dash-categories');
  host.replaceChildren();
  for (const [category, group] of groupByCategory(entries)) {
    host.appendChild(categoryElement(category, group));
  }
  document.getElementById('dash-status').textContent = `${entries.length} OKRs · live from Workbench`;
}

async function load() {
  const report = await WorkbenchConnection.readWorkbench('/okr/summary');
  const retry = document.getElementById('dash-retry');
  if (!report.loaded) {
    document.getElementById('dash-status').textContent = 'Could not load the summary. Press Retry to try again.';
    retry.hidden = false;
    return;
  }
  retry.hidden = true;
  renderDashboard(report.result.okrs);
}

document.getElementById('dash-retry').addEventListener('click', () => {
  load();
});

buildRangeBar();
load();
