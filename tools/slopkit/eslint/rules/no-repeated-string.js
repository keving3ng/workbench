// keg/no-repeated-string: the same string literal three or more times in a file is a magic string.

const REPEAT_LIMIT = 3;
const MIN_LENGTH = 2;
const MODULE_SOURCE_PARENTS = new Set(["ImportDeclaration", "ExportNamedDeclaration", "ExportAllDeclaration", "ImportExpression"]);
const TYPE_PARENTS = new Set(["TSLiteralType", "TSImportType", "TSExternalModuleReference", "TSModuleDeclaration"]);

function isPropertyKey(node) {
  const { parent } = node;
  const isKeyed = parent.type === "Property" || parent.type === "PropertyDefinition" || parent.type === "TSPropertySignature";
  return isKeyed && parent.key === node && !parent.computed;
}

function isCounted(node) {
  if (typeof node.value !== "string" || node.value.length < MIN_LENGTH) {
    return false;
  }
  const parentType = node.parent.type;
  if (MODULE_SOURCE_PARENTS.has(parentType) || TYPE_PARENTS.has(parentType)) {
    return false;
  }
  const isDirective = parentType === "ExpressionStatement" && typeof node.parent.directive === "string";
  return !isDirective && !isPropertyKey(node);
}

export const noRepeatedString = {
  meta: {
    type: "suggestion",
    docs: { description: "A string literal used three or more times in a file needs a named constant" },
    schema: [],
    messages: {
      repeated:
        "The string {{text}} appears {{count}} times in this file. Give it one named constant at the top of the file and use the constant.",
    },
  },
  create(context) {
    const occurrences = new Map();
    return {
      Literal(node) {
        if (isCounted(node)) {
          occurrences.set(node.value, [...(occurrences.get(node.value) ?? []), node]);
        }
      },
      "Program:exit"() {
        for (const [value, nodes] of occurrences) {
          if (nodes.length >= REPEAT_LIMIT) {
            const data = { text: JSON.stringify(value), count: String(nodes.length) };
            context.report({ node: nodes[REPEAT_LIMIT - 1], messageId: "repeated", data });
          }
        }
      },
    };
  },
};
