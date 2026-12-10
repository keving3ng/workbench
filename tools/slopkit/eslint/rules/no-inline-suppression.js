// SLOP002 keg/no-inline-suppression: no eslint-disable, eslint-enable or inline config comment, with or without a reason.
// kegConfig sets noInlineConfig, so these comments have no effect and cannot switch this rule off either.

const DIRECTIVE = /^\s*(eslint-disable-next-line|eslint-disable-line|eslint-disable|eslint-enable)\b/;
const BLOCK_CONFIG = /^\s*(eslint|globals|global|exported)\s/;

function inlineConfigKind(comment) {
  const directive = DIRECTIVE.exec(comment.value);
  if (directive !== null) {
    return directive[1];
  }
  const config = comment.type === "Block" ? BLOCK_CONFIG.exec(comment.value) : null;
  return config === null ? null : `/* ${config[1]} */`;
}

export const noInlineSuppression = {
  meta: {
    type: "problem",
    docs: { description: "Inline ESLint suppressions and config comments are not allowed" },
    schema: [],
    messages: {
      noSuppression:
        "{{kind}} comments are not allowed, even with a reason or a ticket. Delete the comment and fix the code it was hiding. If the rule is wrong for this repo, change the lint config in a separate change that Kevin merges.",
    },
  },
  create(context) {
    return {
      Program() {
        for (const comment of context.sourceCode.getAllComments()) {
          const kind = inlineConfigKind(comment);
          if (kind !== null) {
            context.report({ loc: comment.loc, messageId: "noSuppression", data: { kind } });
          }
        }
      },
    };
  },
};
