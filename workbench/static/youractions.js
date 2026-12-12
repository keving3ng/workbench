"use strict";
(function (root) {
	// BENCH-145: the "Your actions" lane: blocked tickets waiting on your hands, each with numbered steps.
	// Kept out of app.js so a node test can check the step splitting and the rendered lane.
	const STEP_MARKER = /^\s*\d+[.)]\s+/;
	const INLINE_MARKER = /(?:^|\s)(?=\d+[.)]\s)/;
	const BULLET = /^[-*]\s+/;

	// Steps from user_action: numbered markers ("1. ", "2) ") when there are several, otherwise one step per line.
	function splitSteps(text) {
		const source = String(text || "").trim();
		if (!source) return [];
		const numbered = source
			.split(INLINE_MARKER)
			.map((part) => part.replace(STEP_MARKER, "").trim())
			.filter(Boolean);
		if (numbered.length > 1) return numbered;
		return source
			.split(/\r?\n/)
			.map((line) => line.replace(STEP_MARKER, "").replace(BULLET, "").trim())
			.filter(Boolean);
	}

	// deps: el(tag, text, className), empty(title, text), openTask(id), markDone(item, button).
	function create(deps) {
		const { el } = deps;

		function stepList(item) {
			const steps = el("ol", undefined, "action-steps");
			splitSteps(item.user_action).forEach((step) =>
				steps.append(el("li", step)),
			);
			return steps;
		}

		function card(item) {
			const article = el("article", undefined, "action-card");
			const open = el("button", `${item.id} · ${item.title}`, "text-button");
			open.onclick = () => deps.openTask(item.id);
			article.append(open, el("p", item.reason, "muted"), stepList(item));
			if (item.url) {
				const link = el("a", item.url);
				link.href = item.url;
				link.target = "_blank";
				link.rel = "noreferrer";
				article.append(link);
			}
			const done = el("button", "Done: hand back to the agent", "primary");
			done.onclick = () => deps.markDone(item, done);
			article.append(done);
			return article;
		}

		function render(list, payload) {
			list.replaceChildren();
			if (!payload.items.length) {
				list.append(
					deps.empty(
						"Nothing waiting on you",
						"Blocked tickets that need your hands appear here with the exact steps.",
					),
				);
				return;
			}
			payload.items.forEach((item) => list.append(card(item)));
		}

		return { render };
	}

	const api = { create, splitSteps };
	root.WorkbenchYourActions = api;
	if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window === "undefined" ? globalThis : window);
