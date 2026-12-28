import { moduleMatches } from "./boundaries.js";
import { isStringLiteral } from "./import-sources.js";

const MODULE_MODULE = "module";
const REQUIRE = "require";

function requireUse(identifier) {
  const { parent } = identifier;
  if (parent.type !== "CallExpression" || parent.callee !== identifier) {
    return REQUIRE;
  }
  return isStringLiteral(parent.arguments[0]) ? null : "require()";
}

function moduleObjectUse(identifier) {
  const { parent } = identifier;
  const readsOtherMember =
    parent.type === "MemberExpression" &&
    parent.object === identifier &&
    !parent.computed &&
    parent.property.name !== REQUIRE;
  return readsOtherMember ? null : "module.require";
}

export function dynamicLoadByGlobal(identifier) {
  if (identifier.name === REQUIRE) {
    return requireUse(identifier);
  }
  return identifier.name === MODULE_MODULE ? moduleObjectUse(identifier) : null;
}

export function isRequireFactoryModule(source) {
  return moduleMatches(MODULE_MODULE, source);
}
