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

	async function read(api) {
		const session = await api("/auth/session");
		if (!session.signed_in) {
			return { signedIn: false };
		}
		const [asks, actions, pending, active] = await Promise.all([
			api("/boardroom/asks"),
			api("/your-actions"),
			api("/permissions?status=pending"),
			api("/permissions?status=active"),
		]);
		return {
			signedIn: true,
			question: currentQuestion(asks.items),
			rules: [...pending.items, ...active.items],
			olderWaiting: actions.items.some(
				(item) => !String(item.reason).startsWith(QUESTION_WAIT),
			),
		};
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

		function ruleButton(rule, verb, label) {
			const button = el("button", label, "secondary");
			button.onclick = () => deps.decideRule(rule.id, verb, button);
			return button;
		}

		function replaced(current) {
			const verb = current.effect === "allow" ? "Allow" : "Never allow";
			const only = current.conditions && ` Only if: ${current.conditions}`;
			return `Replaces your rule in force: ${verb}. \u201c${current.words}\u201d${only}`;
		}

		function ruleCard(rule) {
			const article = el("article", undefined, "action-card");
			const verb = rule.effect === "allow" ? "Allow" : "Never allow";
			const what = rule.action.replaceAll("_", " ") + " on " + rule.target;
			const said = new Date(rule.said_at * 1000).toLocaleDateString();
			const lines = [
				"You were asked: " + rule.question,
				`You said on ${said}: \u201c${rule.words}\u201d (${rule.source})`,
				rule.conditions && "Only if: " + rule.conditions,
				rule.contradicts && "Goes against: " + rule.contradicts,
				rule.current && replaced(rule.current),
				"Written down by " + rule.proposed_by,
			];
			article.append(
				el("h3", `${verb}: ${what}`),
				...lines.filter(Boolean).map((line) => el("p", line, "prose")),
			);
			const buttons =
				rule.status === "pending"
					? [["confirm", "Confirm"], ["revoke", "Reject"]]
					: [["revoke", "Remove"]];
			article.append(
				...buttons.map(([action, label]) => ruleButton(rule, action, label)),
			);
			return article;
		}

		function ruleSection(rules, status, title) {
			const shown = rules.filter((rule) => rule.status === status);
			return shown.length ? [el("h2", title), ...shown.map(ruleCard)] : [];
		}

		function questionContents(page) {
			if (!page.signedIn) {
				return [
					deps.empty(
						"Sign in to see your question",
						"Use Sign in at the top of the page.",
					),
				];
			}
			const older = "Older tickets still wait on you, under Tasks, in Blocked.";
			if (page.question) {
				const note = page.olderWaiting ? [el("p", older, "muted")] : [];
				return [card(page.question), ...note];
			}
			if (page.olderWaiting) {
				return [deps.empty("No new question", older)];
			}
			if (page.rules?.some((rule) => rule.status === "pending")) {
				return [];
			}
			return [
				deps.empty("Nothing needs you", "A new question will appear here."),
			];
		}

		function contents(page) {
			const rules = page.rules || [];
			return [
				...questionContents(page),
				...ruleSection(rules, "pending", "Permissions to confirm"),
				...ruleSection(rules, "active", "Permissions in force"),
			];
		}

		function render(list, page) {
			list.replaceChildren(...(page ? contents(page) : []));
		}

		return { render };
	}

	const api = { create, read, canMarkDone };
	root.WorkbenchNeedsYou = api;
	if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window === "undefined" ? globalThis : window);
