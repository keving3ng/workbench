const statusLine = document.getElementById("status");
const askList = document.getElementById("asks");

function setStatus(message) {
	statusLine.textContent = message;
}

async function api(path, method = "GET", body) {
	const response = await fetch("/api" + path, {
		method,
		headers: { "Content-Type": "application/json", "X-Workbench-Request": "1" },
		body: body === undefined ? undefined : JSON.stringify(body),
	});
	const result = await response.json().catch(() => ({}));
	if (!response.ok) {
		const failure = new Error(result.error || "HTTP " + response.status);
		failure.status = response.status;
		throw failure;
	}
	return result;
}

function effectText(effect) {
	if (effect === "proceed") {
		return "Goes ahead: ";
	}
	return effect === "refuse" ? "Holds the ticket: " : "";
}

function questionCard(ask) {
	const card = document.createElement("div");
	card.className = "ask question";
	const what = document.createElement("p");
	what.textContent = ask.body.what;
	const why = document.createElement("p");
	why.textContent = "Why: " + ask.body.why;
	const recommendation = document.createElement("p");
	recommendation.textContent = "Recommended: " + ask.body.recommendation;
	const options = document.createElement("ul");
	options.append(
		...ask.body.options.map((option) => {
			const item = document.createElement("li");
			const effect = document.createElement("strong");
			effect.textContent = effectText(option.effect);
			const label = document.createElement("span");
			label.textContent = option.label;
			item.append(effect, label);
			return item;
		}),
	);
	const note = document.createElement("p");
	note.className = "meta";
	note.textContent = "Answer in Telegram. This page does not take answers.";
	card.append(what, why, recommendation, options, note);
	return card;
}

function askCard(ask) {
	if (ask.body.question === true) {
		return questionCard(ask);
	}
	const card = document.createElement("div");
	card.className = "ask";
	const what = document.createElement("p");
	what.textContent = ask.body.what;
	const why = document.createElement("p");
	why.textContent = "Why: " + ask.body.why;
	const fallback = document.createElement("p");
	fallback.textContent =
		"If no answer: " +
		ask.body.default_action +
		" (never approved automatically)";
	const meta = document.createElement("p");
	meta.className = "meta";
	meta.textContent =
		"From " + ask.created_by + " · version " + ask.body.version;
	const approve = document.createElement("button");
	approve.className = "approve";
	approve.textContent = "Approve";
	approve.addEventListener("click", () => resolve(ask, "approved"));
	const reject = document.createElement("button");
	reject.textContent = "Reject";
	reject.addEventListener("click", () => resolve(ask, "rejected"));
	card.append(what, why, fallback, meta, approve, reject);
	return card;
}

async function loadAsks() {
	let data;
	try {
		data = await api("/boardroom/asks");
	} catch (error) {
		askList.replaceChildren();
		setStatus(
			error.status === 403
				? "Sign in to Workbench to see asks."
				: "Could not load asks: " + error.message,
		);
		return;
	}
	setStatus("");
	if (data.items.length === 0) {
		const empty = document.createElement("p");
		empty.className = "empty";
		empty.textContent = "No open asks.";
		askList.replaceChildren(empty);
		return;
	}
	askList.replaceChildren(...data.items.map(askCard));
}

async function resolve(ask, outcome) {
	setStatus("Saving…");
	try {
		await api(
			"/boardroom/asks/" + encodeURIComponent(ask.id) + "/resolve",
			"POST",
			{
				version: ask.body.version,
				outcome,
			},
		);
	} catch (error) {
		setStatus(
			"Not saved: " + error.message + ". Reload to see the current state.",
		);
		return;
	}
	setStatus(outcome === "approved" ? "Approved." : "Rejected.");
	await loadAsks();
}

loadAsks();
