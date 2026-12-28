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
