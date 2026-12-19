'use strict';
(function (root) {
  function linkHidden(session) {
    return !(session && session.login_configured && session.signed_in);
  }

  function fetchStatus(api) {
    return api('/auth/tokens');
  }

  function create(deps) {
    const { el, time, empty } = deps;
    const stamp = value => (value ? time(value) : 'never');

    function entry(title, details) {
      const item = el('li', undefined, 'audit-entry');
      const meta = el('div', undefined, 'audit-meta');
      details.forEach(detail => meta.append(el('span', detail)));
      item.append(el('div', title, 'audit-title'), meta);
      return item;
    }

    function writeEntry(row) {
      const times = row.count === 1 ? 'once' : `${row.count} times`;
      return entry(`${row.actor} · ${row.method} ${row.route}`, [
        times,
        'first seen ' + stamp(row.first_seen),
        'last seen ' + stamp(row.last_seen)
      ]);
    }

    function tokenEntry(row) {
      const revoked = row.revoked_at ? `revoked ${stamp(row.revoked_at)} by ${row.revoked_by || 'unknown'}` : 'active';
      return entry(`${row.label} (${row.agent})`, ['scope ' + row.scope, 'last used ' + stamp(row.last_used_at), revoked]);
    }

    function section(title, rows, toEntry, emptyTitle, emptyBody) {
      const box = el('section', undefined, 'token-status-section');
      box.append(el('h2', title));
      if (!rows.length) {
        box.append(empty(emptyTitle, emptyBody));
        return box;
      }
      const list = el('ol', undefined, 'audit-list');
      rows.forEach(row => list.append(toEntry(row)));
      box.append(list);
      return box;
    }

    function render(data) {
      return [
        el('p', 'Check this before turning on enforce: every write below arrived without a token or a signed-in session.', 'muted'),
        section('Unauthenticated writes', data.unauthenticated_writes || [], writeEntry,
          'No unauthenticated writes', 'Writes without a token or sign-in will appear here.'),
        section('Tokens', data.items || [], tokenEntry, 'No tokens', 'Agent tokens created over the API will appear here.')
      ];
    }

    return { render };
  }

  const api = { create, linkHidden, fetchStatus };
  root.WorkbenchTokenStatus = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
