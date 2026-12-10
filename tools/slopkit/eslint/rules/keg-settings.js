// What kegConfig passes to the keg rules as settings.keg (read from slop.config.json).

import { repoRelativePath } from "./glob.js";

const NO_SETTINGS = {
  root: "",
  ticketPrefixes: [],
  timers: { allow: [] },
  layers: [],
  unassignedFiles: "off",
  restrictedApis: [],
  aliases: [],
};
const DEFAULT_TIMER_ADVICE = "the repo's scheduler or retry module";

export function kegSettings(context) {
  return { ...NO_SETTINGS, ...(context.settings.keg ?? {}) };
}

export function fileInRepo(context) {
  return repoRelativePath(kegSettings(context).root, context.filename);
}

export function timerAdvice(settings) {
  return settings.timers?.use_instead ?? DEFAULT_TIMER_ADVICE;
}
