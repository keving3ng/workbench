// SLOP001 keg/comment-ticket: a comment that admits a shortcut must carry a ticket id.

import { kegSettings } from "./keg-settings.js";
import { findMarker } from "./markers.js";
import { hasTicket } from "./ticket.js";

export const commentTicket = {
  meta: {
    type: "problem",
    docs: { description: "Comments that admit a shortcut need a ticket id" },
    schema: [],
    messages: {
      needsTicket:
        'This comment says "{{marker}}" without a ticket id. Fix it now, or file a ticket and put its id here ({{example}}). Do not explain a shortcut in a comment.',
    },
  },
  create(context) {
    const { ticketPrefixes } = kegSettings(context);
    const example = `${ticketPrefixes[0] ?? "PREFIX"}-123`;
    return {
      Program() {
        for (const comment of context.sourceCode.getAllComments()) {
          const marker = findMarker(comment.value);
          if (marker !== null && !hasTicket(comment.value, ticketPrefixes)) {
            context.report({ loc: comment.loc, messageId: "needsTicket", data: { marker, example } });
          }
        }
      },
    };
  },
};
