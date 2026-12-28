const test = require("node:test");
const assert = require("node:assert/strict");
const NeedsYou = require("../workbench/static/needsyou.js");

class Node {
	constructor(tag, text) {
		this.tagName = tag;
		this.textContent = text || "";
		this.children = [];
	}
	append(...nodes) {
		this.children.push(...nodes);
	}
	replaceChildren(...nodes) {
		this.children = nodes;
	}
}

test("BENCH-309: the page shows one question with no answer control, or that nothing needs Kevin", () => {
	const el = (tag, text) => new Node(tag, text);
	const view = NeedsYou.create({ el, empty: (title) => el("div", title), openTask: () => {} });
	const list = new Node("div");
	const options = [{ label: "Yes", effect: "proceed" }, { label: "No", effect: "refuse" }];
	const question = (what) => ({
		body: { question: true, task_id: "APP-1", what, why: "w", recommendation: "r", options },
	});
	const asks = [{ body: {} }, question("First?"), question("Second?")];
	view.render(list, NeedsYou.currentQuestion(asks));
	assert.equal(list.children.length, 1);
	const texts = list.children[0].children.map((node) => node.textContent);
	assert.equal(texts[1], "First?");
	const shownList = list.children[0].children.find((node) => node.tagName === "ul");
	const shown = shownList.children.map((item) => item.children.map((part) => part.textContent));
	assert.deepEqual(shown, [["Goes ahead: ", "Yes"], ["Holds the ticket: ", "No"]]);
	assert.equal(list.children[0].children.filter((node) => node.tagName === "button").length, 1);
	view.render(list, NeedsYou.currentQuestion([{ body: {} }]));
	assert.equal(list.children[0].textContent, "Nothing needs you");
});

test("BENCH-309: an older Kevin blocker can still be marked done, a pending question cannot", () => {
	const blocked = (owner, reason) => ({ status: "blocked", blocker: { reason, resolution: { owner } } });
	const cases = [
		[blocked("user", "DNS"), true],
		[blocked("shared", "DNS"), true],
		[blocked("agent", "DNS"), false],
		[blocked("user", "Waiting on Kevin: BR-1"), false],
		[{ status: "ready", blocker: null }, false],
	];
	for (const [task, expected] of cases)
		assert.equal(NeedsYou.canMarkDone(task), expected, JSON.stringify(task));
});
