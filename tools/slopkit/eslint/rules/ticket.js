// A ticket id is one of the repo's ticket_prefixes, a dash and a number: BULLPEN-12. "UTF-8" is not one.

const NEVER_MATCHES = /(?!)/;
const REGEXP_SPECIAL = /[.*+?^${}()|[\]\\]/g;

function escapeForRegExp(text) {
  return text.replace(REGEXP_SPECIAL, "\\$&");
}

export function ticketPattern(prefixes) {
  if (prefixes.length === 0) {
    return NEVER_MATCHES;
  }
  return new RegExp(`\\b(${prefixes.map(escapeForRegExp).join("|")})-\\d+\\b`);
}

export function hasTicket(text, prefixes) {
  return typeof text === "string" && ticketPattern(prefixes).test(text);
}
