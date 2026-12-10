// SLOP005 keg/restricted-api: a module or global listed in restricted_apis may only be used under its only_in paths.

import { isAllowedHere, moduleMatches } from "./boundaries.js";
import { dynamicLoadByGlobal, isRequireFactoryModule } from "./dynamic-load.js";
import { globalReferences } from "./global-references.js";
import { restrictedGlobalUse } from "./global-use.js";
import { importSourceVisitors } from "./import-sources.js";
import { fileInRepo, kegSettings } from "./keg-settings.js";
import { hasTicket } from "./ticket.js";

const FIRST_LINE = { line: 1, column: 0 };
const REQUIRED_TEXT_FIELDS = ["id", "match", "use_instead"];

function isValidEntry(entry, ticketPrefixes) {
  const hasText = REQUIRED_TEXT_FIELDS.every((field) => typeof entry[field] === "string" && entry[field] !== "");
  return hasText && hasTicket(entry.ticket, ticketPrefixes);
}

function globalVisitors(context, entries, report, reportDynamic) {
  return {
    "Program:exit"(node) {
      for (const identifier of globalReferences(context.sourceCode, node)) {
        const how = dynamicLoadByGlobal(identifier);
        if (how !== null) {
          reportDynamic(identifier, how);
        }
        for (const entry of entries) {
          const used = restrictedGlobalUse(identifier, entry.match);
          if (used !== null) {
            report(used, entry);
          }
        }
      }
    },
  };
}

function mergeVisitors(first, second) {
  return { ...first, ...second };
}

export const restrictedApi = {
  meta: {
    type: "problem",
    docs: { description: "APIs listed in restricted_apis are only allowed under their only_in paths" },
    schema: [],
    messages: {
      restricted:
        "{{match}} is only allowed in {{onlyIn}}. Use {{useInstead}} instead. ({{ticket}})",
      dynamicLoad:
        '{{how}} loads a module in a way this check cannot read, and restricted_apis apply to this file. Load modules with a static import and a plain string name: import { name } from "module-name".',
      invalidEntry:
        'restricted_apis entry "{{id}}" in slop.config.json needs id, match, use_instead and a ticket id with one of this repo\'s ticket_prefixes. Add the id of the Check ticket that asked for the restriction as "ticket".',
    },
  },
  create(context) {
    const { restrictedApis, ticketPrefixes } = kegSettings(context);
    const invalid = restrictedApis.filter((entry) => !isValidEntry(entry, ticketPrefixes));
    if (invalid.length > 0) {
      const reportInvalid = (entry) => {
        context.report({ loc: FIRST_LINE, messageId: "invalidEntry", data: { id: String(entry.id ?? "(no id)") } });
      };
      return { Program: () => invalid.forEach(reportInvalid) };
    }
    const file = fileInRepo(context);
    const entries = restrictedApis.filter((entry) => !isAllowedHere(entry, file));
    const report = (node, entry) => {
      const onlyIn = (entry.only_in ?? []).join(", ") || "no file";
      const data = { match: entry.match, onlyIn, useInstead: entry.use_instead, ticket: entry.ticket };
      context.report({ node, messageId: "restricted", data });
    };
    if (entries.length === 0) {
      return {};
    }
    const reportDynamic = (node, how) => {
      context.report({ node, messageId: "dynamicLoad", data: { how } });
    };
    const onSource = (source) => {
      if (isRequireFactoryModule(source.value)) {
        reportDynamic(source, source.value);
      }
      entries.filter((entry) => moduleMatches(entry.match, source.value)).forEach((entry) => report(source, entry));
    };
    const importVisitors = importSourceVisitors(onSource, (node) => reportDynamic(node, "import()"));
    return mergeVisitors(importVisitors, globalVisitors(context, entries, report, reportDynamic));
  },
};
