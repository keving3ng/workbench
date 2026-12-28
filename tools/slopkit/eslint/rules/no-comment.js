const REFERENCE_DIRECTIVE = /^\/\s*<(?:reference|amd-[a-z-]+)\s[^>]*\/>\s*$/;

function isExempt(comment) {
  return comment.type === "Shebang" || (comment.type === "Line" && REFERENCE_DIRECTIVE.test(comment.value));
}

export const noComment = {
  meta: {
    type: "problem",
    docs: { description: "Code carries no comments" },
    schema: [],
    messages: {
      noComment:
        "Code carries no comments. Delete it. If it explains a choice, check the code is correct and fix it if not; " +
        "if the code needs explaining, rewrite it; a reason or shortcut goes on the ticket.",
    },
  },
  create(context) {
    return {
      Program() {
        for (const comment of context.sourceCode.getAllComments().filter((each) => !isExempt(each))) {
          context.report({ loc: comment.loc, messageId: "noComment" });
        }
      },
    };
  },
};
