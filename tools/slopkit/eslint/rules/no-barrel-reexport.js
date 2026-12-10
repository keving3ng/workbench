// keg/no-barrel-reexport: an index file may not re-export from other files.

import path from "node:path";

const INDEX_FILE = /^index\.[cm]?[jt]sx?$/;

export const noBarrelReexport = {
  meta: {
    type: "problem",
    docs: { description: "index files may not re-export from other files" },
    schema: [],
    messages: {
      barrel:
        'Delete this re-export. Importers must import from "{{source}}" itself, the file that defines the name, so the origin of every import is visible.',
    },
  },
  create(context) {
    if (!INDEX_FILE.test(path.basename(context.filename))) {
      return {};
    }
    const reportReexport = (node) => {
      if (node.source !== null && node.source !== undefined) {
        context.report({ node, messageId: "barrel", data: { source: node.source.value } });
      }
    };
    return { ExportAllDeclaration: reportReexport, ExportNamedDeclaration: reportReexport };
  },
};
