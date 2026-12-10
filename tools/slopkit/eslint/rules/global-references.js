// References to names the file does not declare: undeclared globals and globals the ESLint config declares.

function isDeclaredInFile(variable) {
  return variable.defs.length > 0;
}

export function globalReferences(sourceCode, programNode) {
  const globalScope = sourceCode.getScope(programNode);
  const configured = globalScope.variables.filter((variable) => !isDeclaredInFile(variable));
  const resolved = configured.flatMap((variable) => variable.references);
  return [...globalScope.through, ...resolved].map((reference) => reference.identifier);
}
