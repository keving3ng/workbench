// Every way a file names another module, as one list of visitors: import, export from, import(), require().
// onComputedImport is called for an import() whose argument is not a string literal.

export function isStringLiteral(node) {
  return node?.type === "Literal" && typeof node.value === "string";
}

function isRequireCall(node) {
  return node.callee.type === "Identifier" && node.callee.name === "require" && isStringLiteral(node.arguments[0]);
}

const IGNORE = () => {};

export function importSourceVisitors(onSource, onComputedImport = IGNORE) {
  const fromDeclaration = (node) => {
    if (isStringLiteral(node.source)) {
      onSource(node.source);
    }
  };
  return {
    ImportDeclaration: fromDeclaration,
    ExportNamedDeclaration: fromDeclaration,
    ExportAllDeclaration: fromDeclaration,
    ImportExpression(node) {
      if (isStringLiteral(node.source)) {
        onSource(node.source);
        return;
      }
      onComputedImport(node);
    },
    TSExternalModuleReference(node) {
      if (isStringLiteral(node.expression)) {
        onSource(node.expression);
      }
    },
    CallExpression(node) {
      if (isRequireCall(node)) {
        onSource(node.arguments[0]);
      }
    },
  };
}
