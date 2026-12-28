const NAMED_BY_THE_AUTHOR = new Set(["Variable", "Parameter", "FunctionName", "ClassName", "CatchClause", "Type"]);

function scopesUnder(scope) {
  return [scope, ...scope.childScopes.flatMap(scopesUnder)];
}

function authorDefinitions(scope) {
  const definitions = scope.variables.flatMap((variable) => variable.defs);
  return definitions.filter((definition) => NAMED_BY_THE_AUTHOR.has(definition.type));
}

export const noVagueName = {
  meta: {
    type: "suggestion",
    docs: { description: "names you choose must say what the value holds or does" },
    schema: [
      {
        type: "object",
        properties: { names: { type: "array", items: { type: "string" }, uniqueItems: true } },
        required: ["names"],
        additionalProperties: false,
      },
    ],
    messages: {
      vague:
        "'{{name}}' does not say what this holds or does. Name it for its meaning in this domain, for example `invoice`, `retryCount`, `loadUserById`. When destructuring, rename: `{ {{name}}: invoices }`.",
    },
  },
  create(context) {
    const vagueNames = new Set(context.options[0].names);
    const reported = new Set();
    const reportIfVague = (definition) => {
      const nameNode = definition.name;
      if (!vagueNames.has(nameNode.name) || reported.has(nameNode)) {
        return;
      }
      reported.add(nameNode);
      context.report({ node: nameNode, messageId: "vague", data: { name: nameNode.name } });
    };
    return {
      "Program:exit"(program) {
        const scopes = scopesUnder(context.sourceCode.getScope(program));
        scopes.flatMap(authorDefinitions).forEach(reportIfVague);
      },
    };
  },
};
