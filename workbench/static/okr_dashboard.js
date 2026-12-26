const DAILY_INTERVAL_HOURS = 24;
const OVERDUE_INTERVALS = 2;
const SECONDS_PER_HOUR = 3600;
const MS_PER_SECOND = 1000;
const STALLED_AFTER_HOURS = 3;
const LAST_DATA_FORMAT = { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' };
const NEAR_TARGET_SHARE = 0.2;
const STATUS_WORDS = { green: 'On target', yellow: 'Just off target', red: 'Off target' };
const UNIT_FORMAT = {
  s: (value) => `${Math.round(value)} s`,
  min: (value) => `${value} min`,
  '%': (value) => `${value}%`,
  h: (value) => `${value} h`,
  $: (value) => `~$${value}`,
  count: (value) => `${value}`,
};
const UNIT_TITLES = { s: 'Seconds', min: 'Minutes', '%': 'Percent', h: 'Hours', $: 'Dollars', count: 'Count' };

function formatValue(entry) {
  if (entry.value === null) return 'No value yet';
  return UNIT_FORMAT[entry.unit] ? UNIT_FORMAT[entry.unit](entry.value) : `${entry.value} ${entry.unit}`;
}

function missesTarget(entry) {
  return entry.direction === 'lower' ? entry.value > entry.target : entry.value < entry.target;
}

function targetStatus(entry) {
  if (entry.value === null || entry.target === null || !entry.direction) return 'none';
  if (!missesTarget(entry)) return 'green';
  const miss = Math.abs(entry.value - entry.target);
  return miss <= NEAR_TARGET_SHARE * Math.abs(entry.target) ? 'yellow' : 'red';
}

function isOffTarget(entry) {
  return ['yellow', 'red'].includes(targetStatus(entry));
}

function targetText(entry, status) {
  if (entry.target === null || !entry.direction) return 'No target yet';
  if (status === 'none') return 'No value yet';
  const comparison = entry.direction === 'lower' ? 'under' : 'at least';
  return `${STATUS_WORDS[status]} · ${comparison} ${formatValue({ value: entry.target, unit: entry.unit })}`;
}

function trendVerdict(entry) {
  if (!entry.direction || entry.trend.change === 'flat') return '';
  const improving = (entry.direction === 'lower') === (entry.trend.change === 'down');
  return improving ? 'better' : 'worse';
}

function trendText(entry) {
  const usual = formatValue({ value: entry.trend.usual, unit: entry.unit });
  if (entry.trend.change === 'flat') return `→ Steady, usually ${usual}`;
  const verdict = trendVerdict(entry);
  const movement = entry.trend.change === 'up' ? '▲ Up' : '▼ Down';
  return `${movement} from the usual ${usual}${verdict ? ` · ${verdict}` : ''}`;
}

function ageText(entry) {
  if (entry.live) return `worked out live · ${entry.weekly ? 'week of ' : ''}${dateText(entry.day, { from: entry.day, to: entry.day })}`;
  if (entry.age_hours === null) return entry.fills_in || 'no recording';
  const overdue = entry.age_hours > OVERDUE_INTERVALS * DAILY_INTERVAL_HOURS;
  const text = entry.age_hours < 1 ? 'recorded under 1 h ago' : `recorded ${Math.round(entry.age_hours)} h ago`;
  return overdue ? `${text} · overdue` : text;
}

function lastDataText(freshestAgeHours) {
  if (freshestAgeHours === Infinity) return 'No data yet.';
  const recordedAt = new Date(Date.now() - freshestAgeHours * SECONDS_PER_HOUR * MS_PER_SECOND);
  return `Last data ${recordedAt.toLocaleString(undefined, LAST_DATA_FORMAT)}.`;
}

function collectorWarning(collector, entries) {
  const recorded = entries.filter((entry) => !entry.live && entry.age_hours !== null);
  const freshest = Math.min(...recorded.map((entry) => entry.age_hours));
  if (collector?.last_error) return `Collection is failing (${collector.last_error}). ${lastDataText(freshest)}`;
  if (freshest <= STALLED_AFTER_HOURS) return '';
  return `Nothing collected for over ${STALLED_AFTER_HOURS} hours. ${lastDataText(freshest)}`;
}

function groupByCategory(entries) {
  const groups = new Map();
  for (const entry of entries) {
    if (!groups.has(entry.category)) groups.set(entry.category, []);
    groups.get(entry.category).push(entry);
  }
  return groups;
}

function textElement(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

function hasGraph(entry) {
  return Boolean(entry.metric) && entry.value !== null;
}

function nameElement(entry) {
  if (!hasGraph(entry)) return textElement('div', 'name', entry.title);
  const button = textElement('button', 'name', entry.title);
  button.type = 'button';
  button.setAttribute('aria-pressed', 'false');
  button.addEventListener('click', () => {
    graphState.series = null;
    selectOkr(entry);
    writeGraphState();
  });
  selectButtons.set(entry.metric, button);
  return button;
}

function tileElement(entry) {
  const status = targetStatus(entry);
  const overdue = entry.age_hours !== null && entry.age_hours > OVERDUE_INTERVALS * DAILY_INTERVAL_HOURS;
  const tile = textElement('div', `dash-tile ${status}`, '');
  tile.append(
    nameElement(entry),
    textElement('div', 'value', formatValue(entry)),
    textElement('div', `status ${status}`, targetText(entry, status)),
  );
  if (entry.trend) tile.append(textElement('div', `trend ${trendVerdict(entry)}`, trendText(entry)));
  else if (entry.value !== null) tile.append(textElement('div', 'trend', 'Too few recordings for a trend'));
  tile.append(textElement('div', `age${overdue ? ' overdue' : ''}`, ageText(entry)));
  if (!entry.metric) tile.append(textElement('div', 'age', 'No history kept'));
  return tile;
}

const GRAPH_RANGES = [7, 30, 90];
const GROUPINGS = ['day', 'week'];
const WIDE_SCREEN = '(min-width: 1000px) and (min-height: 501px)';
const selectButtons = new Map();
let shownGraph = null;
let drawnWidth = null;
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
    okr: params.get('okr'),
    series: params.get('series'),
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
  if (graphState.okr) params.set('okr', graphState.okr);
  if (graphState.series) params.set('series', graphState.series);
  history.replaceState(null, '', `?${params}`);
}

function currentSpan() {
  return graphState.custom ?? windowEndingOn(graphState.endDay, graphState.days);
}

function changeGraphs(change) {
  Object.assign(graphState, change);
  writeGraphState();
  syncRangeBar();
  drawGraph();
}

function partEntriesFor(entry) {
  const siblings = summaryEntries.filter((other) => (
    other.metric && other.ticket && other.ticket === entry.ticket && other.unit === entry.unit
  ));
  return siblings.length ? siblings : [entry];
}

function selectOkr(entry) {
  graphState.okr = entry.metric;
  const entries = partEntriesFor(entry);
  shownGraph = { entries, title: entry.title, sharedTitle: sharedTitle(entries), dailyByMetric: null };
  if (!entries.some((other) => other.metric === graphState.series)) graphState.series = null;
  buildSeriesFilter(shownGraph);
  syncSeries();
  loadHistory(shownGraph);
}

function sharedTitle(entries) {
  const [first, ...others] = entries.map((entry) => entry.title.split(' '));
  const differsAt = first.findIndex((word, index) => others.some((words) => words[index] !== word));
  return first.slice(0, differsAt === -1 ? first.length : differsAt).join(' ');
}

function shortNameOf(entry, graph) {
  if (graph.entries.length < 2) return '';
  return entry.title.slice(graph.sharedTitle.length).trim() || entry.title;
}

function visibleEntries() {
  return shownGraph.entries.filter((entry) => !graphState.series || entry.metric === graphState.series);
}

function showSeries(series) {
  graphState.series = series;
  writeGraphState();
  syncSeries();
  drawGraph();
}

function syncSeries() {
  const visible = visibleEntries();
  for (const [metric, button] of selectButtons) {
    button.setAttribute('aria-pressed', String(visible.some((entry) => entry.metric === metric)));
  }
  for (const button of document.getElementById('graph-key').children) {
    button.setAttribute('aria-pressed', String(button.dataset.series === (graphState.series ?? '')));
  }
  const title = visible.length === 1 ? visible[0].title : shownGraph.sharedTitle.replace(/,$/, '');
  document.getElementById('graph-title').textContent = title || shownGraph.title;
}

function seriesButton(text, series, className) {
  const button = textElement('button', className, text);
  button.type = 'button';
  button.dataset.series = series ?? '';
  button.addEventListener('click', () => showSeries(series));
  return button;
}

function buildSeriesFilter(graph) {
  const key = document.getElementById('graph-key');
  key.replaceChildren();
  if (graph.entries.length < 2) return;
  key.append(seriesButton('Show all', null, 'every-part'));
  graph.entries.forEach((entry, slot) => (
    key.append(seriesButton(shortNameOf(entry, graph), entry.metric, `part-${slot}`))
  ));
}

function firstEntryToShow(entries) {
  const withHistory = entries.filter(hasGraph);
  return withHistory.find((entry) => entry.metric === graphState.okr)
    ?? withHistory.find((entry) => targetStatus(entry) === 'red')
    ?? withHistory.find(isOffTarget)
    ?? withHistory[0];
}

async function loadHistory(graph) {
  const chart = document.getElementById('graph-chart');
  document.getElementById('graph-note').textContent = '';
  chart.replaceChildren();
  chart.textContent = 'Loading…';
  const reports = await Promise.all(graph.entries.map((entry) => (
    WorkbenchConnection.readWorkbench(`/okr/history?metric=${encodeURIComponent(entry.metric)}`)
  )));
  if (graph !== shownGraph) return;
  if (reports.some((report) => !report.loaded)) {
    chart.textContent = 'Could not load this graph. Click the card to try again.';
    return;
  }
  graph.dailyByMetric = reports.map((report) => dailyPoints(report.result));
  drawGraph();
}

function partFor(entry, span, previousSpan) {
  const slot = shownGraph.entries.indexOf(entry);
  const daily = shownGraph.dailyByMetric[slot];
  const points = groupPoints(pointsInWindow(daily, span), graphState.grouping);
  return {
    name: entry.title,
    shortName: shortNameOf(entry, shownGraph),
    slot,
    points,
    previous: graphState.compare ? groupPoints(pointsInWindow(daily, previousSpan), graphState.grouping) : null,
    target: entry.target,
    trend: trendline(points, span),
    label: (value) => formatValue({ value, unit: entry.unit }),
  };
}

function redrawIfWidthChanged() {
  if (document.getElementById('graph-chart').clientWidth !== drawnWidth) drawGraph();
}

function drawGraph() {
  if (!shownGraph?.dailyByMetric) return;
  drawnWidth = document.getElementById('graph-chart').clientWidth;
  const span = currentSpan();
  const previousSpan = previousWindowOf(span);
  const parts = visibleEntries().map((entry) => partFor(entry, span, previousSpan));
  drawChart(document.getElementById('graph-chart'), {
    span,
    previousSpan,
    parts,
    valueTitle: UNIT_TITLES[shownGraph.entries[0].unit] ?? shownGraph.entries[0].unit,
    smallestStep: shownGraph.entries[0].unit === 'count' ? 1 : 0,
  });
  const short = parts.filter((part) => part.points.length < TREND_MIN_SAMPLES);
  document.getElementById('graph-note').textContent = short.length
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
  const status = textElement('p', 'muted', '');
  status.id = 'graph-range';
  const note = textElement('p', 'muted', '');
  note.id = 'graph-note';
  const options = document.createElement('details');
  options.open = matchMedia(WIDE_SCREEN).matches;
  options.append(
    textElement('summary', '', 'More options'),
    labelled('From', from),
    labelled('To', to),
    labelled('Group by', grouping),
    labelled('Compare previous period', compare),
    note,
  );
  bar.append(status, options);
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

function statusCounts(entries) {
  const count = (status) => entries.filter((entry) => targetStatus(entry) === status).length;
  return `${count('red')} red · ${count('yellow')} yellow · ${count('green')} green · ${count('none')} without a status`;
}

function categorySummary(entries) {
  const off = entries.filter(isOffTarget).length;
  return off ? `${off} off target` : 'nothing off target';
}

function categoryElement(category, entries, shownFirst) {
  const details = document.createElement('details');
  details.className = 'dash-category';
  details.open = entries.some((entry) => isOffTarget(entry) || entry === shownFirst);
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
  selectButtons.clear();
  const shownFirst = firstEntryToShow(entries);
  const host = document.getElementById('dash-categories');
  host.replaceChildren();
  for (const [category, group] of groupByCategory(entries)) {
    host.appendChild(categoryElement(category, group, shownFirst));
  }
  document.getElementById('dash-status').textContent = `${entries.length} OKRs · ${statusCounts(entries)}`;
  if (shownFirst) selectOkr(shownFirst);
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
  const warning = document.getElementById('dash-collector');
  warning.textContent = collectorWarning(report.result.collector, report.result.okrs);
  warning.hidden = !warning.textContent;
}

document.getElementById('dash-retry').addEventListener('click', () => {
  load();
});

addEventListener('resize', redrawIfWidthChanged);
buildRangeBar();
load();
