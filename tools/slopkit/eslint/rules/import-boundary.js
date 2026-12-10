// SLOP004 keg/import-boundary: a file may only import its own layer and the layers its layer lists in may_import.

import { importVerdict, layerOf, layerOfImport, resolveImport } from "./boundaries.js";
import { importSourceVisitors } from "./import-sources.js";
import { fileInRepo, kegSettings } from "./keg-settings.js";

const FIRST_LINE = { line: 1, column: 0 };

function describeLayer(layer) {
  return `${layer.name} (${[layer.files].flat().join(", ")})`;
}

function allowedLayers(fromLayer, layers) {
  const allowed = layers.filter((layer) => (fromLayer.may_import ?? []).includes(layer.name));
  return allowed.length === 0 ? "no other layer" : allowed.map(describeLayer).join(", ");
}

export const importBoundary = {
  meta: {
    type: "problem",
    docs: { description: "Imports must follow the layers in slop.config.json" },
    schema: [],
    messages: {
      denied:
        "{{from}} may not import {{target}}. {{from}} may import: {{allowed}}. Move the code both need into a layer {{from}} may import, or call {{target}} through one. Do not add {{target}} to may_import to make this pass.",
      unassignedTarget:
        "{{target}} is in no layer, so {{from}} may not import it. Move it under the files of a layer {{from}} may import. A new layer is a lint config change that Kevin merges on its own.",
      unassigned:
        "This file is in no layer. Move it under a layer's files in slop.config.json. A new layer is a lint config change that Kevin merges on its own.",
    },
  },
  create(context) {
    const { layers, unassignedFiles, aliases } = kegSettings(context);
    const file = fileInRepo(context);
    const fromLayer = layerOf(file, layers);
    if (layers.length === 0) {
      return {};
    }
    if (fromLayer === null) {
      return unassignedFiles === "error" ? { Program: () => context.report({ loc: FIRST_LINE, messageId: "unassigned" }) } : {};
    }
    const mustBeAssigned = unassignedFiles === "error";
    return importSourceVisitors((source) => {
      const target = resolveImport(file, source.value, aliases);
      if (target === null) {
        return;
      }
      const targetLayer = layerOfImport(target, layers);
      if (targetLayer === null && mustBeAssigned) {
        context.report({ node: source, messageId: "unassignedTarget", data: { target, from: fromLayer.name } });
      }
      if (importVerdict(fromLayer, targetLayer) === "denied") {
        const data = { from: fromLayer.name, target: targetLayer.name, allowed: allowedLayers(fromLayer, layers) };
        context.report({ node: source, messageId: "denied", data });
      }
    });
  },
};
