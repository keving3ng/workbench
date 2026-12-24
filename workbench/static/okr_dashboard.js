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
  return tile;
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

load();
