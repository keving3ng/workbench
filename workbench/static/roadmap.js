'use strict';
(function (root) {
  const UNDATED_FORECASTS = {
    nothing_left: 'Nothing left, ready to close',
    no_tickets: 'No tickets yet',
    paused: 'Paused',
    partly_paused: 'Partly paused, no date',
    no_history: 'Not enough finished work to tell'
  };
  const BEYOND_FORECAST = 'More than a year out';
  const NOTE = 'Forecast is the likely finish date if milestones are taken in this order, at the speed milestone tickets have been ' +
    'finished lately. Blocked tickets and anything waiting on you can push it later.';

  function dayText(day, today) {
    const yearFromToday = `${Number(today.slice(0, 4)) + 1}${today.slice(4)}`;
    const options = { day: 'numeric', month: 'short', year: day >= yearFromToday ? 'numeric' : undefined, timeZone: 'UTC' };
    return new Date(day + 'T00:00:00Z').toLocaleDateString('en-GB', options);
  }

  function groupsOf(roadmap) {
    return [
      { title: 'This week', range: `to ${dayText(roadmap.week_end, roadmap.today)}`, items: roadmap.groups.week, empty: 'Nothing is due this week.' },
      { title: 'This month', range: `to ${dayText(roadmap.month_end, roadmap.today)}`, items: roadmap.groups.month, empty: 'Nothing else is due this month.' },
      { title: 'Later', range: 'or no date yet', items: roadmap.groups.later, empty: 'Nothing is planned for later.' }
    ];
  }

  function ticketsText(item) {
    return item.blocked_tickets ? `${item.open_tickets} open, ${item.blocked_tickets} blocked` : `${item.open_tickets} open`;
  }

  function forecastFact(item, today) {
    const { state, date, late } = item.forecast;
    if (state !== 'ok') return { text: UNDATED_FORECASTS[state], late: false };
    if (!date) return { text: BEYOND_FORECAST, late };
    const finish = dayText(date, today);
    return { text: late ? `${finish}, after the due date` : finish, late };
  }

  function dueFacts(item, today) {
    if (!item.target_date) return [];
    const due = dayText(item.target_date, today);
    return [{ name: 'Due', text: item.overdue ? `${due}, overdue` : due, late: item.overdue }];
  }

  function factsOf(item, today) {
    return [...dueFacts(item, today), { name: 'Tickets', text: ticketsText(item), late: false }, { name: 'Forecast', ...forecastFact(item, today) }];
  }

  function make(doc, tag, text, className) {
    const node = doc.createElement(tag);
    if (text) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function factRow(doc, fact) {
    const row = make(doc, 'div');
    row.append(make(doc, 'dt', fact.name), make(doc, 'dd', fact.text, fact.late ? 'roadmap-late' : ''));
    return row;
  }

  function itemRow(doc, item, today) {
    const row = make(doc, 'li', '', 'roadmap-item');
    const about = make(doc, 'div');
    const heading = make(doc, 'h3');
    const link = make(doc, 'a', item.title);
    link.href = `/?view=milestones#${encodeURIComponent(item.id)}`;
    heading.append(link);
    about.append(heading);
    if (item.outcome) about.append(make(doc, 'p', item.outcome, 'roadmap-outcome'));
    const facts = make(doc, 'dl', '', 'roadmap-facts');
    facts.append(...factsOf(item, today).map(fact => factRow(doc, fact)));
    row.append(about, facts);
    return row;
  }

  function groupSection(doc, group, today) {
    const section = make(doc, 'section', '', 'roadmap-group');
    const heading = make(doc, 'h2', group.title);
    heading.append(make(doc, 'span', group.range));
    section.append(heading);
    if (!group.items.length) {
      section.append(make(doc, 'p', group.empty, 'roadmap-empty'));
      return section;
    }
    const list = make(doc, 'ul', '', 'roadmap-list');
    list.append(...group.items.map(item => itemRow(doc, item, today)));
    section.append(list);
    return section;
  }

  function failureText(report) {
    if (report.denied) return 'Sign in to Workbench to see the roadmap.';
    return `The roadmap did not load: ${report.error?.message || report.result?.error || 'unknown error'}. Reload the page to try again.`;
  }

  async function show(doc, readWorkbench) {
    const minutesEast = -new Date().getTimezoneOffset();
    const report = await readWorkbench(`/roadmap?tz=${minutesEast}`);
    const status = doc.getElementById('roadmap-status');
    if (!report.loaded) {
      status.textContent = failureText(report);
      return;
    }
    status.textContent = NOTE;
    doc.getElementById('roadmap-groups').replaceChildren(...groupsOf(report.result).map(group => groupSection(doc, group, report.result.today)));
  }

  const api = { groupsOf, factsOf, show };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else show(root.document, root.WorkbenchConnection.readWorkbench);
})(typeof window === 'undefined' ? globalThis : window);
