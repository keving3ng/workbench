'use strict';
(function (root) {
  const OWNERS_WITH_USER_ACTION = ['user', 'shared'];
  const QUESTION_FIELDS = ['kind', 'recommendation', 'options'];
  const CLAIMED_OR_WAITING = ['in_progress', 'waiting_for_results'];

  function formValues(blocker) {
    const resolution = blocker.resolution || {};
    return [blocker.cause, blocker.reason, resolution.owner, resolution.action, resolution.user_action,
      resolution.task_id, resolution.url].map(value => String(value || '').replace(/\r\n?/g, '\n').trim());
  }

  function withUnshownFields(edited, stored) {
    const kept = { ...stored.resolution };
    const owner = edited.resolution.owner;
    if (owner !== 'agent') delete kept.condition;
    if (!OWNERS_WITH_USER_ACTION.includes(owner)) QUESTION_FIELDS.forEach(name => delete kept[name]);
    const checkAfter = stored.check_after_default ? null : stored.check_after ?? null;
    return { ...edited, check_after: checkAfter, resolution: { ...kept, ...edited.resolution } };
  }

  function create({ el, labels, blockers }) {
    function field(form, label, name, value, type = 'input') {
      const wrap = el('label', label);
      const input = el(type);
      input.name = name;
      input.value = value ?? '';
      if (type === 'textarea') input.rows = 4;
      wrap.append(input);
      form.append(wrap);
      return input;
    }

    function addOptions(select, placeholder, entries) {
      select.append(el('option', placeholder));
      select.firstChild.value = '';
      entries.forEach(([value, label]) => {
        const option = el('option', label);
        option.value = value;
        select.append(option);
      });
    }

    function statusField(form, task) {
      const state = field(form, 'Status', 'status', '', 'select');
      labels.states.filter(name => name === task.status || !CLAIMED_OR_WAITING.includes(name)).forEach(name => {
        const option = el('option', labels.names[name]);
        option.value = name;
        state.append(option);
      });
      state.value = task.status;
      return state;
    }

    function blockerFields(form, state, task) {
      const box = el('fieldset', undefined, 'blocker-fields');
      const hint = 'Choose a structured cause when it fits. Custom reasons can describe anything.';
      box.append(el('legend', 'Why is this blocked?'), el('p', hint, 'muted'));
      const blocker = task.blocker;
      form.storedBlocker = task.status === 'blocked' ? blocker : null;
      const resolution = blocker?.resolution;
      const cause = field(box, 'Cause', 'blocker_cause', '', 'select');
      addOptions(cause, 'Choose a cause', Object.entries(blockers.causes));
      cause.value = blocker?.cause || '';
      const reason = field(box, 'Specific reason (including any custom details)', 'blocker_reason', blocker?.reason || '', 'textarea');
      const owner = field(box, 'Who can unblock?', 'blocker_owner', '', 'select');
      addOptions(owner, 'Choose an owner', Object.entries(blockers.owners));
      owner.value = resolution?.owner || '';
      const action = field(box, 'Exact next action', 'blocker_action', resolution?.action || '', 'textarea');
      const userActionLabel = 'Your specific action (required for a shared resolution)';
      const userAction = field(box, userActionLabel, 'blocker_user_action', resolution?.user_action || '', 'textarea');
      field(box, 'Related task (optional)', 'blocker_task_id', resolution?.task_id || '');
      const url = field(box, 'Resolution link (optional)', 'blocker_url', resolution?.url || '');
      url.type = 'url';
      const sync = () => {
        box.hidden = state.value !== 'blocked';
        box.querySelectorAll('input,select,textarea').forEach(input => {
          input.disabled = box.hidden;
        });
        [cause, reason, owner, action].forEach(input => {
          input.required = !box.hidden;
        });
        const ownerActs = OWNERS_WITH_USER_ACTION.includes(owner.value);
        userAction.closest('label').hidden = !ownerActs;
        userAction.disabled = box.hidden || !ownerActs;
        userAction.required = !box.hidden && owner.value === 'shared';
      };
      state.onchange = sync;
      owner.onchange = sync;
      sync();
      return box;
    }

    function readBlocker(form, data) {
      const elements = form.elements;
      if (data.status === 'blocked') {
        const owner = elements.blocker_owner.value;
        const edited = {
          cause: elements.blocker_cause.value,
          reason: elements.blocker_reason.value,
          resolution: {
            owner,
            action: elements.blocker_action.value,
            user_action: OWNERS_WITH_USER_ACTION.includes(owner) ? elements.blocker_user_action.value : '',
            task_id: elements.blocker_task_id.value,
            url: elements.blocker_url.value
          }
        };
        const stored = form.storedBlocker;
        if (!stored) data.blocker = edited;
        else if (formValues(edited).join('\0') !== formValues(stored).join('\0')) {
          data.blocker = withUnshownFields(edited, stored);
        }
      }
      Object.keys(data).filter(key => key.startsWith('blocker_')).forEach(key => delete data[key]);
    }

    function cancellationFields(form, state, task) {
      const box = el('fieldset', undefined, 'cancellation-fields');
      const hint = "Choose Won't do when this work is intentionally not being pursued, and record why so future agents and humans have context.";
      box.append(el('legend', 'Cancellation outcome'), el('p', hint, 'muted'));
      const current = task.cancellation;
      const resolution = field(box, 'Resolution', 'cancellation_resolution', '', 'select');
      labels.cancellationChoices.forEach(([value, label]) => {
        const option = el('option', label);
        option.value = value;
        resolution.append(option);
      });
      resolution.value = current?.resolution || (task.status === 'cancelled' ? '' : 'wont_do');
      const reason = field(box, "Reason (required for Won't do)", 'cancellation_reason', current?.reason || '', 'textarea');
      reason.placeholder = "Explain why this ticket won't be done, is duplicate/superseded, or was cancelled…";
      const previousChange = state.onchange;
      const sync = () => {
        box.hidden = state.value !== 'cancelled';
        box.querySelectorAll('input,select,textarea').forEach(input => {
          input.disabled = box.hidden;
        });
        reason.required = !box.hidden && resolution.value === 'wont_do';
      };
      state.onchange = () => {
        if (previousChange) previousChange();
        sync();
      };
      resolution.onchange = sync;
      sync();
      return box;
    }

    function readCancellation(form, data) {
      if (data.status === 'cancelled') {
        const resolution = form.elements.cancellation_resolution?.value || '';
        const reason = (form.elements.cancellation_reason?.value || '').trim();
        data.cancellation = resolution ? { resolution, reason } : null;
      } else if (data.status) {
        data.cancellation = null;
      }
      Object.keys(data).filter(key => key.startsWith('cancellation_')).forEach(key => delete data[key]);
    }

    function readEdit(form, data, task) {
      readBlocker(form, data);
      readCancellation(form, data);
      if (data.status === task.status) delete data.status;
    }

    return { field, statusField, blockerFields, readBlocker, cancellationFields, readCancellation, readEdit };
  }

  const api = { create };
  root.WorkbenchTaskForms = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
