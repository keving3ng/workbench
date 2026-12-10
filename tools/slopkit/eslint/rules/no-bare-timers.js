// SLOP003 keg/no-bare-timers: timers and sleeps hide ordering problems. Only the paths in timers.allow may use them.

import { matchesAnyGlob, repoRelativePath } from "./glob.js";
import { globalReferences } from "./global-references.js";
import { kegSettings, timerAdvice } from "./keg-settings.js";

const TIMER_GLOBALS = new Set(["setTimeout", "setInterval", "setImmediate"]);
const GLOBAL_OBJECTS = new Set(["globalThis", "window", "global", "self"]);
const TIMER_MODULES = new Set(["timers", "node:timers", "timers/promises", "node:timers/promises"]);
const SLEEP_NAMES = new Set(["sleep", "delay", "wait"]);

function calledName(callee) {
  if (callee.type === "Identifier") {
    return callee.name;
  }
  if (callee.type === "MemberExpression" && !callee.computed && callee.property.type === "Identifier") {
    return callee.property.name;
  }
  return null;
}

function isTimerOnGlobalObject(node) {
  return (
    node.object.type === "Identifier" &&
    GLOBAL_OBJECTS.has(node.object.name) &&
    node.property.type === "Identifier" &&
    TIMER_GLOBALS.has(node.property.name)
  );
}

function isRequireOfTimers(node) {
  const [firstArgument] = node.arguments;
  return (
    node.callee.type === "Identifier" &&
    node.callee.name === "require" &&
    firstArgument?.type === "Literal" &&
    TIMER_MODULES.has(firstArgument.value)
  );
}

function timerVisitors(context, report) {
  return {
    "Program:exit"(node) {
      for (const identifier of globalReferences(context.sourceCode, node)) {
        if (TIMER_GLOBALS.has(identifier.name)) {
          report(identifier, identifier.name);
        }
      }
    },
    MemberExpression(node) {
      if (isTimerOnGlobalObject(node)) {
        report(node, node.property.name);
      }
    },
    ImportDeclaration(node) {
      if (TIMER_MODULES.has(node.source.value)) {
        report(node, node.source.value);
      }
    },
    ImportExpression(node) {
      if (node.source.type === "Literal" && TIMER_MODULES.has(node.source.value)) {
        report(node, node.source.value);
      }
    },
    CallExpression(node) {
      const name = calledName(node.callee);
      if (name !== null && SLEEP_NAMES.has(name)) {
        report(node, `${name}()`);
      }
      if (isRequireOfTimers(node)) {
        report(node, node.arguments[0].value);
      }
    },
  };
}

export const noBareTimers = {
  meta: {
    type: "problem",
    docs: { description: "Timers and sleeps are only allowed in the paths listed in timers.allow" },
    schema: [],
    messages: {
      bareTimer:
        "{{name}}: a timer here hides an ordering problem. Await the event or promise that signals readiness. Real scheduling and retry go through {{useInstead}}.",
    },
  },
  create(context) {
    const settings = kegSettings(context);
    if (matchesAnyGlob(repoRelativePath(settings.root, context.filename), settings.timers.allow ?? [])) {
      return {};
    }
    const useInstead = timerAdvice(settings);
    const report = (node, name) => {
      context.report({ node, messageId: "bareTimer", data: { name, useInstead } });
    };
    return timerVisitors(context, report);
  },
};
