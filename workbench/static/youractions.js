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

	// Only http(s) links render: a stored javascript: or data: URL must never become a clickable href.
	function httpUrl(value) {
		if (!value) return null;
		try {
			const parsed = new URL(String(value));
			return parsed.protocol === "https:" || parsed.protocol === "http:"
				? parsed.href
				: null;
		} catch {
			return null;
		}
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
			const safeUrl = httpUrl(item.url);
			if (safeUrl) {
				const link = el("a", item.url);
				link.href = safeUrl;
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
			// BENCH-148: orphaned claims the server's lease sweep put back in ready in the last day.
			const requeued = payload.requeued_last_day || 0;
			if (requeued)
				list.append(
					el(
						"p",
						`${requeued} abandoned ticket${requeued === 1 ? "" : "s"} returned to ready in the last day after its agent's lease ran out.`,
						"muted",
					),
				);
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

	const api = { create, splitSteps, httpUrl };
	root.WorkbenchYourActions = api;
	if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window === "undefined" ? globalThis : window);
