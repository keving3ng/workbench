"use strict";
(function (root) {
	const QUESTION_WAIT = "Waiting on Kevin:";
	const KEVIN_OWNERS = ["user", "shared"];

	function currentQuestion(asks) {
		return asks.find((ask) => ask.body.question === true) || null;
	}

	function canMarkDone(task) {
		const blocker = task.status === "blocked" ? task.blocker : null;
		return (
			KEVIN_OWNERS.includes(blocker?.resolution?.owner) &&
			!String(blocker.reason).startsWith(QUESTION_WAIT)
		);
	}

	function effectText(effect) {
		if (effect === "proceed") {
			return "Goes ahead: ";
		}
		return effect === "refuse" ? "Holds the ticket: " : "";
	}

	function create(deps) {
		const { el } = deps;

		function card(ask) {
			const article = el("article", undefined, "action-card");
			const ticket = el("button", ask.body.task_id, "text-button");
			ticket.onclick = () => deps.openTask(ask.body.task_id);
			const options = el("ul");
			options.append(
				...ask.body.options.map((option) => {
					const item = el("li");
					item.append(
						el("strong", effectText(option.effect)),
						el("span", option.label),
					);
					return item;
				}),
			);
			article.append(
				ticket,
				el("h3", ask.body.what),
				el("p", "Why: " + ask.body.why, "prose"),
				el("p", "Recommended: " + ask.body.recommendation, "prose"),
				options,
				el("p", "Answer in Telegram. This page does not take answers.", "muted"),
			);
			return article;
		}

		function render(list, question) {
			list.replaceChildren(
				question
					? card(question)
					: deps.empty(
							"Nothing needs you",
							"Older blocked tickets are under Tasks, in Blocked.",
						),
			);
		}

		return { render };
	}

	const api = { create, currentQuestion, canMarkDone };
	root.WorkbenchNeedsYou = api;
	if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window === "undefined" ? globalThis : window);
