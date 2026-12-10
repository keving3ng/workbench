// Layer and restricted-API semantics, shared with the Python checkers.
// slopkit/tests/fixtures/boundary-cases.json is the contract: every implementation must give those verdicts.

import path from "node:path";

import { matchesAnyGlob } from "./glob.js";

const SOURCE_EXTENSIONS = [".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"];
const INDEX_FILES = SOURCE_EXTENSIONS.map((extension) => `/index${extension}`);
const WILDCARD = "*";
const NODE_SCHEME = "node:";
const OUTSIDE_REPO = "..";

function globsOf(value) {
  return Array.isArray(value) ? value : [value];
}

// Layer globs match without regard to letter case: src/Web and src/web are the same directory on macOS and Windows.
function inLayer(relativePath, layer) {
  const globs = globsOf(layer.files).map((glob) => glob.toLowerCase());
  return matchesAnyGlob(relativePath.toLowerCase(), globs);
}

// A file belongs to the first layer whose `files` matches it.
export function layerOf(relativePath, layers) {
  return layers.find((layer) => inLayer(relativePath, layer)) ?? null;
}

function withoutExtension(target) {
  const extension = SOURCE_EXTENSIONS.find((candidate) => target.toLowerCase().endsWith(candidate));
  return extension === undefined ? target : target.slice(0, -extension.length);
}

// An import names a file without its extension, or a directory. These are the files it can mean.
export function importCandidates(target) {
  const stem = withoutExtension(target);
  return [target, ...SOURCE_EXTENSIONS.map((extension) => stem + extension), ...INDEX_FILES.map((index) => target + index)];
}

export function layerOfImport(target, layers) {
  const candidates = importCandidates(target);
  return layers.find((layer) => candidates.some((candidate) => inLayer(candidate, layer))) ?? null;
}

function isRelative(specifier) {
  return specifier === "." || specifier === ".." || specifier.startsWith("./") || specifier.startsWith("../");
}

function resolveRelative(fromFile, specifier) {
  const target = path.posix.normalize(path.posix.join(path.posix.dirname(fromFile), specifier));
  return target === OUTSIDE_REPO || target.startsWith(`${OUTSIDE_REPO}/`) ? null : target;
}

function aliasPrefix(pattern) {
  return pattern.endsWith(WILDCARD) ? pattern.slice(0, -WILDCARD.length) : null;
}

function throughAlias(specifier, alias) {
  const prefix = aliasPrefix(alias.pattern);
  if (prefix === null) {
    return specifier === alias.pattern ? alias.target : null;
  }
  return specifier.startsWith(prefix) ? alias.target.replace(WILDCARD, specifier.slice(prefix.length)) : null;
}

function longestFirst(aliases, key) {
  return [...aliases].sort((left, right) => right[key].length - left[key].length);
}

// The repo-relative path an import points at, or null for a package or a path outside the repo.
// Aliases are tsconfig `paths` entries as { pattern: "@lib/*", target: "src/lib/*" }; the longest pattern wins.
export function resolveImport(fromFile, specifier, aliases) {
  if (isRelative(specifier)) {
    return resolveRelative(fromFile, specifier);
  }
  for (const alias of longestFirst(aliases, "pattern")) {
    const target = throughAlias(specifier, alias);
    if (target !== null) {
      return target;
    }
  }
  return null;
}

function aliasedForm(target, alias) {
  const targetPrefix = aliasPrefix(alias.target);
  if (targetPrefix === null) {
    return target === alias.target ? alias.pattern : null;
  }
  return target.startsWith(targetPrefix) ? alias.pattern.replace(WILDCARD, target.slice(targetPrefix.length)) : null;
}

// The alias spelling of a repo-relative path, or null when no alias covers it. The longest target wins.
export function aliasFor(target, aliases) {
  for (const alias of longestFirst(aliases, "target")) {
    const aliased = aliasedForm(target, alias);
    if (aliased !== null) {
      return aliased;
    }
  }
  return null;
}

// "allowed", "denied", or "unassigned" when the importing file or the target is in no layer.
export function importVerdict(fromLayer, targetLayer) {
  if (fromLayer === null || targetLayer === null) {
    return "unassigned";
  }
  const isAllowed = fromLayer.name === targetLayer.name || (fromLayer.may_import ?? []).includes(targetLayer.name);
  return isAllowed ? "allowed" : "denied";
}

function withoutNodeScheme(name) {
  return name.startsWith(NODE_SCHEME) ? name.slice(NODE_SCHEME.length) : name;
}

// A restricted module matches itself and its subpaths, with or without "node:".
export function moduleMatches(match, source) {
  const wanted = withoutNodeScheme(match);
  const actual = withoutNodeScheme(source);
  return actual === wanted || actual.startsWith(`${wanted}/`);
}

export function isAllowedHere(entry, relativePath) {
  return matchesAnyGlob(relativePath, entry.only_in ?? []);
}
