// Finds uses of a restricted global such as `fetch` or `process.env`, starting from a reference to its root name.
// A use is safe only when it provably reads a different member (`process.argv`, `const { argv } = process`) or
// only asks for the type (`typeof process`). Anything else can reach the restricted member, so it is reported:
// an alias, an argument, a computed member, a rest pattern.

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

// Whether `const { ... } = object` can take the member called name: by that key, a computed key or a rest element.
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

// `node` evaluates to the object named so far; `names` are the member names still to follow.
// Returns the node to report, or null when this use provably stays away from the restricted member.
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

// `match` is the restricted global, dotted for a member: "fetch", "process.env". `fetch` and `globalThis.fetch` are the same.
// A match such as "node:child_process" or "lodash/merge" can only be a module, never a global.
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
