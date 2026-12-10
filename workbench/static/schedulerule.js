'use strict';
(function (root) {
  const DEFAULT_INTERVAL_MINUTES = 1440;
  const DEFAULT_DAILY_TIME = '02:00';
  const SECONDS_PER_MINUTE = 60;

  // Interval rules are edited in minutes so 30-minute and seconds-only rules survive a save (BENCH-120).
  function intervalMinutes(recurrence) {
    if (recurrence.seconds) return recurrence.seconds / SECONDS_PER_MINUTE;
    if (recurrence.minutes) return recurrence.minutes;
    if (recurrence.hours) return recurrence.hours * 60;
    return DEFAULT_INTERVAL_MINUTES;
  }

  function recurrenceFromForm(raw) {
    const kind = raw.recurrence_kind || 'daily';
    if (kind === 'interval') return { kind, minutes: Number(raw.interval_minutes || DEFAULT_INTERVAL_MINUTES) };
    if (kind === 'cron') return { kind, cron: (raw.cron || '').trim() };
    return { kind: 'daily', time: (raw.daily_time || DEFAULT_DAILY_TIME).trim() };
  }

  // Schedules run in UTC, so the list says so.
  function ruleLabel(schedule) {
    const recurrence = schedule.recurrence || {};
    const kind = recurrence.kind;
    let label = schedule.recurrence_label || recurrence.label;
    if (!label) {
      if (kind === 'daily') label = 'Daily at ' + recurrence.time;
      else if (kind === 'interval') label = 'Every ' + intervalMinutes(recurrence) + ' minutes';
      else label = 'Cron (' + (recurrence.cron || '') + ')';
    }
    const runsInUtc = kind === 'daily' || kind === 'cron';
    return runsInUtc && !label.endsWith('UTC') ? label + ' UTC' : label;
  }

  const api = { intervalMinutes, recurrenceFromForm, ruleLabel };
  root.WorkbenchScheduleRule = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
