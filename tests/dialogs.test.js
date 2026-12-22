'use strict';
const test = require('node:test'), assert = require('node:assert/strict');
const Dialogs = require('../workbench/static/dialogs.js');

function openDialog(answer) {
  const handlers = {};
  const field = { value: '', matches: () => true };
  const dialog = {
    open: true,
    contains: () => true,
    addEventListener: (name, handler) => { handlers[name] = handler; },
    close() { this.open = false; handlers.close(); },
  };
  const asked = [];
  Dialogs.guardTypedText(dialog, message => { asked.push(message); return answer; });
  handlers.focusin({ target: field });
  const escape = () => {
    let kept = false;
    handlers.cancel({ target: dialog, preventDefault: () => { kept = true; } });
    return kept;
  };
  return { dialog, field, asked, escape };
}

test('BENCH-266: leaving a dialog asks first only when text was typed', () => {
  const untouched = openDialog(false);
  assert.equal(untouched.escape(), false);
  assert.equal(untouched.asked.length, 0);
  const typed = openDialog(false);
  typed.field.value = 'Half a comment';
  assert.equal(typed.escape(), true);
  Dialogs.requestClose(typed.dialog);
  assert.equal(Dialogs.mayClose({}), true);
  assert.equal(typed.dialog.open, true);
  assert.equal(typed.asked.length, 2);
  const discarded = openDialog(true);
  discarded.field.value = 'Half a comment';
  Dialogs.requestClose(discarded.dialog);
  assert.equal(discarded.dialog.open, false);
});
