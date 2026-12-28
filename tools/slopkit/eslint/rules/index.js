import { commentTicket } from "./comment-ticket.js";
import { importBoundary } from "./import-boundary.js";
import { noBareTimers } from "./no-bare-timers.js";
import { noBarrelReexport } from "./no-barrel-reexport.js";
import { noComment } from "./no-comment.js";
import { noInlineSuppression } from "./no-inline-suppression.js";
import { noRepeatedString } from "./no-repeated-string.js";
import { noSwallowedCatch } from "./no-swallowed-catch.js";
import { noVagueName } from "./no-vague-name.js";
import { preferPathAlias } from "./prefer-path-alias.js";
import { restrictedApi } from "./restricted-api.js";

export const kegPlugin = {
  meta: { name: "keg" },
  rules: {
    "comment-ticket": commentTicket,
    "import-boundary": importBoundary,
    "no-bare-timers": noBareTimers,
    "no-barrel-reexport": noBarrelReexport,
    "no-comment": noComment,
    "no-inline-suppression": noInlineSuppression,
    "no-repeated-string": noRepeatedString,
    "no-swallowed-catch": noSwallowedCatch,
    "no-vague-name": noVagueName,
    "prefer-path-alias": preferPathAlias,
    "restricted-api": restrictedApi,
  },
};
