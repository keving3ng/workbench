// The one glob dialect of slop.config.json (timers.allow, layers, only_in), shared with the Python checkers:
//   **/  any number of directories (also none)     **  anything, across directories
//   *    anything inside one path segment          ?   one character inside a segment
// Paths are relative to the repo root with forward slashes. slopkit/tests/fixtures/glob-cases.json is the contract.

import path from "node:path";

const REGEXP_SPECIAL = /[.+^${}()|[\]\\]/g;
const GLOB_TOKEN = /\*\*\/|\*\*|\*|\?/g;
const TOKEN_PATTERNS = { "**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]" };

export function globToRegExp(glob) {
  const escaped = glob.replace(REGEXP_SPECIAL, "\\$&");
  const pattern = escaped.replace(GLOB_TOKEN, (token) => TOKEN_PATTERNS[token]);
  return new RegExp(`^${pattern}$`);
}

export function matchesAnyGlob(relativePath, globs) {
  return globs.some((glob) => globToRegExp(glob).test(relativePath));
}

export function repoRelativePath(root, filename) {
  return path.relative(root, filename).split(path.sep).join("/");
}
