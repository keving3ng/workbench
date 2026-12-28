const GLOBAL_OBJECTS = new Set(["globalThis", "window", "global", "self"]);
const GLOBAL_NAME = /^[A-Za-z_$][\w$]*(\.[A-Za-z_$][\w$]*)*$/;

function propertyName(member) {
  if (!member.computed && member.property.type === "Identifier") {
    return member.property.name;
  }
  return member.property.type === "Literal" ? String(member.property.value) : null;
}

function keyName(property) {
  if (property.type !== "Property" || property.computed) {
    return null;
  }
  return property.key.type === "Identifier" ? property.key.name : String(property.key.value);
}

function patternTakes(pattern, name) {
  return pattern.properties.some((property) => [null, name].includes(keyName(property)));
}

function isTypeofOperand(node) {
  return node.parent.type === "UnaryExpression" && node.parent.operator === "typeof";
}

function destructuringOf(node) {
  const { parent } = node;
  const isDestructured = parent.type === "VariableDeclarator" && parent.init === node && parent.id.type === "ObjectPattern";
  return isDestructured ? parent.id : null;
}

function memberUse(member, names) {
  const name = propertyName(member);
  if (name === null) {
    return member;
  }
  return name === names[0] ? restrictedUse(member, names.slice(1)) : null;
}

function restrictedUse(node, names) {
  if (names.length === 0) {
    return node;
  }
  if (isTypeofOperand(node)) {
    return null;
  }
  const { parent } = node;
  if (parent.type === "MemberExpression" && parent.object === node) {
    return memberUse(parent, names);
  }
  const pattern = destructuringOf(node);
  if (pattern !== null) {
    return patternTakes(pattern, names[0]) ? parent : null;
  }
  return node;
}

export function restrictedGlobalUse(identifier, match) {
  if (!GLOBAL_NAME.test(match)) {
    return null;
  }
  const names = match.split(".");
  if (identifier.name === names[0]) {
    return restrictedUse(identifier, names.slice(1));
  }
  return GLOBAL_OBJECTS.has(identifier.name) ? restrictedUse(identifier, names) : null;
}
