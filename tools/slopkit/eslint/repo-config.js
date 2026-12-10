// Reads the repo-owned slop.config.json, the same file slop.py reads.

import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import ts from "typescript";

const CONFIG_NAME = "slop.config.json";
const DEFAULT_TS_PATHS = ["src"];
const DEFAULT_TSCONFIG = "tsconfig.json";

function readRawConfig(root) {
  const configPath = path.join(root, CONFIG_NAME);
  if (!existsSync(configPath)) {
    throw new Error(`${configPath} not found. kegConfig({ root }) needs the repo root that holds ${CONFIG_NAME}.`);
  }
  return JSON.parse(readFileSync(configPath, "utf8"));
}

function toRepoPath(root, absolutePath) {
  return path.relative(root, absolutePath).split(path.sep).join("/");
}

// tsconfig `paths` (following `extends`) as [{ pattern: "@lib/*", target: "src/lib/*" }], targets relative to the repo root.
// Only the first target of each alias counts. A missing or unreadable tsconfig gives no aliases; SLOP010 reports it.
function readAliases(root, tsconfigPath) {
  const parsed = ts.getParsedCommandLineOfConfigFile(tsconfigPath, {}, { ...ts.sys, onUnRecoverableConfigFileDiagnostic: () => {} });
  const paths = parsed?.options.paths ?? {};
  const base = parsed?.options.pathsBasePath ?? parsed?.options.baseUrl ?? path.dirname(tsconfigPath);
  return Object.entries(paths).map(([pattern, targets]) => ({
    pattern,
    target: toRepoPath(root, path.resolve(base, targets[0])),
  }));
}

export function readRepoConfig(root) {
  const raw = readRawConfig(root);
  const typescript = raw.ts ?? {};
  const tsconfig = path.join(root, typescript.tsconfig ?? DEFAULT_TSCONFIG);
  return {
    root,
    tsPaths: typescript.paths ?? DEFAULT_TS_PATHS,
    tsconfig,
    aliases: readAliases(root, tsconfig),
    react: typescript.react === true,
    ticketPrefixes: raw.ticket_prefixes ?? [],
    timers: raw.timers ?? { allow: [] },
    layers: raw.layers ?? [],
    unassignedFiles: raw.unassigned_files ?? "off",
    restrictedApis: raw.restricted_apis ?? [],
  };
}
