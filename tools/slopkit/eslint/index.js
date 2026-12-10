// @keg/eslint-config: conventions.md as an ESLint flat config.
//
// In a repo that vendors the kit, eslint.config.js is:
//   import { kegConfig } from "./tools/slopkit/eslint/index.js";
//   export default kegConfig({ root: import.meta.dirname });

import path from "node:path";

import { createTypeScriptImportResolver } from "eslint-import-resolver-typescript";
import { importX } from "eslint-plugin-import-x";
import tseslint from "typescript-eslint";

import { conventionRules, testFileRules } from "./convention-rules.js";
import { readRepoConfig } from "./repo-config.js";
import { kegPlugin } from "./rules/index.js";

const TS_EXTENSIONS = "{ts,tsx,mts,cts}";
const IGNORED = ["**/node_modules/**", "**/dist/**", "**/build/**", "**/coverage/**", "tools/slopkit/**"];
const TEST_DIRECTORY_NAMES = ["test", "tests"];

function sourceGlobs(tsPaths) {
  return tsPaths.map((tsPath) => `${tsPath}/**/*.${TS_EXTENSIONS}`);
}

// Only files inside ts.paths, so this block never makes ESLint pick up files the TypeScript block does not parse.
function testGlobsUnder(tsPath) {
  const globs = [
    `${tsPath}/**/*.test.${TS_EXTENSIONS}`,
    `${tsPath}/**/*.spec.${TS_EXTENSIONS}`,
    `${tsPath}/**/__tests__/**/*.${TS_EXTENSIONS}`,
  ];
  if (TEST_DIRECTORY_NAMES.includes(path.basename(tsPath))) {
    globs.push(`${tsPath}/**/*.${TS_EXTENSIONS}`);
  }
  return globs;
}

function typescriptBlock(repo) {
  return {
    name: "keg/typescript",
    files: sourceGlobs(repo.tsPaths),
    extends: [tseslint.configs.strictTypeChecked],
    plugins: { "import-x": importX, keg: kegPlugin },
    languageOptions: {
      parserOptions: { projectService: true, tsconfigRootDir: repo.root },
    },
    settings: {
      ...importX.flatConfigs.typescript.settings,
      "import-x/resolver-next": [createTypeScriptImportResolver({ project: repo.tsconfig })],
      keg: repo,
    },
    rules: conventionRules,
  };
}

function testFilesBlock(repo) {
  return { name: "keg/test-files", files: repo.tsPaths.flatMap(testGlobsUnder), rules: testFileRules };
}

export function kegConfig({ root }) {
  if (typeof root !== "string" || root === "") {
    throw new Error("kegConfig needs { root: import.meta.dirname } so it can find slop.config.json and tsconfig.json.");
  }
  const repo = readRepoConfig(root);
  return tseslint.config(
    { name: "keg/ignores", ignores: IGNORED },
    { name: "keg/linter-options", linterOptions: { noInlineConfig: true } },
    typescriptBlock(repo),
    testFilesBlock(repo),
  );
}
