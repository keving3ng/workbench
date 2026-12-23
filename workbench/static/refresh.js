'use strict';
(function (root) {
  function createRefresher({ fetchMarker, redraw, pageHidden, onFailure, onRecovered }) {
    let known = null;
    let failing = false;
    let running = false;

    function remember(marker) {
      known = marker;
    }

    async function tick() {
      if (pageHidden()) return 'hidden';
      if (running) return 'busy';
      running = true;
      try {
        const marker = await fetchMarker();
        const changed = marker !== known;
        if (changed) {
          await redraw();
          known = marker;
        }
        if (failing) {
          failing = false;
          onRecovered();
        }
        return changed ? 'redrawn' : 'unchanged';
      } catch (error) {
        const firstFailure = !failing;
        failing = true;
        onFailure(error, firstFailure);
        return 'failed';
      } finally {
        running = false;
      }
    }

    return { remember, tick };
  }

  const FIELD_TAGS = ['INPUT', 'TEXTAREA', 'SELECT'];
  const TICKET_NUMBER = /[A-Z]-\d/;

  function scopeOf(node) {
    const names = [];
    let holder = node.closest('[id],article[aria-label]');
    while (holder) {
      names.push(holder.id || holder.getAttribute('aria-label'));
      if (holder.id) break;
      holder = holder.parentElement?.closest('[id],article[aria-label]');
    }
    return names.join('<');
  }

  function nameOf(node) {
    const text = node.getAttribute('aria-label') || node.getAttribute('href') || node.textContent || '';
    return [node.getAttribute('name'), node.getAttribute('type'), text].join('|');
  }

  function exactName(node) {
    return node.getAttribute('data-place') || nameOf(node);
  }

  function withoutCounts(name) {
    return name.replace(/\d+/g, '#');
  }

  function peers(page, node) {
    return Array.from(page.querySelectorAll(node.tagName))
      .filter(peer => scopeOf(peer) === scopeOf(node) && exactName(peer) === exactName(node));
  }

  function describe(page, node) {
    const alike = peers(page, node);
    return {
      id: node.id, tag: node.tagName, scope: scopeOf(node), name: exactName(node), index: alike.indexOf(node), count: alike.length
    };
  }

  function locate(page, place) {
    if (place.id) return page.getElementById(place.id);
    const nearby = Array.from(page.querySelectorAll(place.tag)).filter(node => scopeOf(node) === place.scope);
    const same = nearby.filter(node => exactName(node) === place.name);
    if (same.length) {
      const orderIsSafe = place.count === 1 || FIELD_TAGS.includes(place.tag);
      return same.length === place.count && orderIsSafe ? same[place.index] : null;
    }
    if (TICKET_NUMBER.test(place.name)) return null;
    const recounted = nearby.filter(node => withoutCounts(nameOf(node)) === withoutCounts(place.name));
    return recounted.length === 1 ? recounted[0] : null;
  }

  function hasFocus(page) {
    const focused = page.activeElement;
    return Boolean(focused) && focused !== page.body && !focused.closest('dialog:not([open])');
  }

  function capturePlace(page) {
    const focused = hasFocus(page) ? page.activeElement : null;
    return {
      focus: focused && describe(page, focused),
      node: focused,
      selection: typeof focused?.selectionStart === 'number' ? [focused.selectionStart, focused.selectionEnd] : null,
      sections: Array.from(page.querySelectorAll('details[open]>summary')).map(node => describe(page, node))
    };
  }

  function restorePlace(page, place) {
    place.sections.forEach(section => {
      const summary = locate(page, section);
      if (summary) summary.parentElement.open = true;
    });
    if (!place.focus || page.activeElement === place.node) return;
    const target = locate(page, place.focus);
    if (!target) return;
    target.focus({ preventScroll: true });
    if (place.selection) target.setSelectionRange(...place.selection);
  }

  function returnToRow(page, place, key) {
    if (hasFocus(page)) return;
    if (place) restorePlace(page, place);
    if (hasFocus(page)) return;
    const row = Array.from(page.querySelectorAll('[data-place]')).find(node => node.getAttribute('data-place') === key);
    if (row) row.focus();
  }

  function keepingPlace(page, draw) {
    const place = capturePlace(page);
    draw();
    restorePlace(page, place);
  }

  const api = { createRefresher, capturePlace, restorePlace, returnToRow, keepingPlace, hasFocus };
  root.WorkbenchRefresh = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
