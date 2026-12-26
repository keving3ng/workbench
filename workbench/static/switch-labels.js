'use strict';
(function (root) {
  const OLD_LABEL = 'human-only';
  const NEW_LABEL = 'no-bullpen';
  const KEPT_NUMBERS = [75, 90, 118, 123, 125, 126, 136, 146, 157];
  const KEPT = new Set(KEPT_NUMBERS.map(number => `OPENVBALL-${number}`));
  const LIST = `/tasks?project_id=openvball&label=${OLD_LABEL}&status=active&compact=false&limit=100`;

  const switchedLabels = labels => [...new Set([...labels.filter(label => label !== OLD_LABEL), NEW_LABEL])];

  async function openTickets(api) {
    const tickets = [];
    let offset = 0;
    while (offset !== null && offset !== undefined) {
      const page = await api(`${LIST}&offset=${offset}`);
      tickets.push(...page.items);
      offset = page.next_offset;
    }
    return tickets.sort((left, right) => Number(KEPT.has(right.id)) - Number(KEPT.has(left.id)));
  }

  async function switchTickets(api, tickets) {
    const failed = [];
    for (const ticket of tickets) {
      try {
        await api(`/tasks/${ticket.id}`, 'PATCH', { version: ticket.version, labels: switchedLabels(ticket.labels) });
      } catch (error) {
        failed.push(`${ticket.id}: ${error.message}`);
      }
    }
    return { switched: tickets.length - failed.length, failed };
  }

  function row(doc, ticket, ticked, onChange) {
    const box = doc.createElement('input');
    box.type = 'checkbox';
    box.checked = ticked;
    box.addEventListener('change', onChange);
    const text = doc.createElement('span');
    text.textContent = `${ticket.id} ${ticket.title}`;
    const label = doc.createElement('label');
    label.append(box, text);
    const item = doc.createElement('li');
    item.append(label);
    return { item, box, ticket };
  }

  async function show(doc, api, confirmed) {
    const status = doc.getElementById('status');
    const button = doc.getElementById('switch');
    let rows = [];
    const ticked = () => rows.filter(each => each.box.checked).map(each => each.ticket);
    const count = () => {
      button.textContent = `Switch ${ticked().length} tickets`;
      button.disabled = ticked().length === 0;
    };
    async function list(message) {
      const unticked = new Set([...KEPT, ...rows.filter(each => !each.box.checked).map(each => each.ticket.id)]);
      rows = (await openTickets(api)).map(ticket => row(doc, ticket, !unticked.has(ticket.id), count));
      doc.getElementById('tickets').replaceChildren(...rows.map(each => each.item));
      status.textContent = message;
      button.hidden = rows.length === 0;
      count();
    }
    const failure = error => {
      status.textContent = `That did not work: ${error.message}. Reload the page to try again.`;
    };
    button.addEventListener('click', async () => {
      const chosen = ticked();
      if (!confirmed(`Switch ${chosen.length} tickets to ${NEW_LABEL}?`)) return;
      button.disabled = true;
      status.textContent = 'Switching…';
      try {
        const { switched, failed } = await switchTickets(api, chosen);
        await list([`Switched ${switched}. Failed ${failed.length}.`, ...failed].join('\n'));
      } catch (error) {
        failure(error);
      }
    });
    try {
      const session = await api('/auth/session');
      if (!session.signed_in) {
        status.textContent = 'Sign in first: open Workbench, tap Sign in, then come back to this page.';
        const link = doc.createElement('a');
        link.href = '/';
        link.textContent = 'Open Workbench';
        doc.getElementById('tickets').replaceChildren(link);
        return;
      }
      await list(`${OLD_LABEL} tickets, the kept ones first.`);
    } catch (error) {
      failure(error);
    }
  }

  async function api(path, method = 'GET', body) {
    const response = await fetch('/api' + path, {
      method,
      headers: { 'Content-Type': 'application/json', 'X-Workbench-Request': '1' },
      body: body === undefined ? undefined : JSON.stringify(body)
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || `HTTP ${response.status}`);
    return result;
  }

  if (typeof module !== 'undefined' && module.exports) module.exports = { show };
  else show(root.document, api, message => root.confirm(message));
})(typeof window === 'undefined' ? globalThis : window);
