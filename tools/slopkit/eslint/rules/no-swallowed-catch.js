// keg/no-swallowed-catch: a catch block must use the caught error or throw.

const FUNCTION_TYPES = new Set(["FunctionDeclaration", "FunctionExpression", "ArrowFunctionExpression"]);

function childNodes(node, visitorKeys) {
  const keys = visitorKeys[node.type] ?? [];
  return keys.flatMap((key) => node[key]).filter((child) => child !== null && typeof child === "object");
}

// A throw inside a nested function does not run as part of this catch, so it does not count.
function containsThrow(node, visitorKeys) {
  if (node.type === "ThrowStatement") {
    return true;
  }
  if (FUNCTION_TYPES.has(node.type)) {
    return false;
  }
  return childNodes(node, visitorKeys).some((child) => containsThrow(child, visitorKeys));
}

function usesCaughtError(context, catchClause) {
  const variables = context.sourceCode.getDeclaredVariables(catchClause);
  return variables.some((variable) => variable.references.length > 0);
}

export const noSwallowedCatch = {
  meta: {
    type: "problem",
    docs: { description: "A catch block must use the caught error or rethrow" },
    schema: [],
    messages: {
      swallowed:
        "This catch swallows the error. Use the caught error (log it with context, or return a failure that carries it) or rethrow it. If the failure is expected, test for the condition before the call.",
    },
  },
  create(context) {
    const { visitorKeys } = context.sourceCode;
    return {
      CatchClause(node) {
        if (!usesCaughtError(context, node) && !containsThrow(node.body, visitorKeys)) {
          context.report({ node, messageId: "swallowed" });
        }
      },
    };
  },
};
