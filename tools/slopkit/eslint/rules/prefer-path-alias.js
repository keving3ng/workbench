// keg/prefer-path-alias: a relative import whose target a tsconfig path alias covers must use the alias.

import { aliasFor, resolveImport } from "./boundaries.js";
import { importSourceVisitors } from "./import-sources.js";
import { fileInRepo, kegSettings } from "./keg-settings.js";

const NO_ALIASES = [];

function isRelative(specifier) {
  return specifier.startsWith(".");
}

export const preferPathAlias = {
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: "Use the tsconfig path alias when one covers the import" },
    schema: [],
    messages: {
      useAlias: 'Import this as "{{alias}}". A tsconfig path alias covers it, and aliases stay correct when files move.',
    },
  },
  create(context) {
    const { aliases } = kegSettings(context);
    const file = fileInRepo(context);
    return importSourceVisitors((source) => {
      const target = isRelative(source.value) ? resolveImport(file, source.value, NO_ALIASES) : null;
      const alias = target === null ? null : aliasFor(target, aliases);
      if (alias === null) {
        return;
      }
      const quote = source.raw[0];
      context.report({
        node: source,
        messageId: "useAlias",
        data: { alias },
        fix: (fixer) => fixer.replaceText(source, `${quote}${alias}${quote}`),
      });
    });
  },
};
