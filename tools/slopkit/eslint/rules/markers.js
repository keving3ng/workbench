// Comment markers that admit a shortcut (SLOP001), shared with sloplib/markers.py.
// slopkit/tests/fixtures/marker-cases.json is the contract.
// Upper-case tags count anywhere. In lower case "todo" and "hack" are ordinary words ("the todo list"),
// so they only count when written as a tag, directly before a colon or an opening bracket.

const UPPER_CASE_TAG = /\b(TODO|HACK|XXX)\b/;
const LOWER_CASE_TAG = /\b(todo|hack|xxx)(?=\s*[:(])/i;
const PHRASE = /\b(fixme|for now|temporarily|workaround|stopgap|quick fix)\b/i;
const MARKERS = [UPPER_CASE_TAG, LOWER_CASE_TAG, PHRASE];

export function findMarker(text) {
  for (const pattern of MARKERS) {
    const match = pattern.exec(text);
    if (match !== null) {
      return match[0];
    }
  }
  return null;
}
