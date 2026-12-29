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

test("BENCH-309: the page shows one question with no answer control, or that nothing needs Kevin", async () => {
	const el = (tag, text) => new Node(tag, text);
	const view = NeedsYou.create({ el, empty: (title) => el("div", title), openTask: () => {} });
	const list = new Node("div");
	const options = [{ label: "Yes", effect: "proceed" }, { label: "No", effect: "refuse" }];
	const question = (what) => ({
		body: { question: true, task_id: "APP-1", what, why: "w", recommendation: "r", options },
	});
	const asks = [{ body: {} }, question("First?"), question("Second?")];
	const server = (signedIn, items, actions) => async (path) => {
		if (path === "/auth/session") return { signed_in: signedIn };
		assert.ok(signedIn, `signed out must not read ${path}`);
		if (path.startsWith("/permissions")) return { items: [] };
		return { items: path === "/your-actions" ? actions : items };
	};
	const older = [{ reason: "DNS" }];
	const pending = [{ reason: "Waiting on Kevin: BR-1" }];
	const show = async (...state) => view.render(list, await NeedsYou.read(server(...state)));
	await show(true, asks, pending);
	assert.equal(list.children.length, 1);
	const texts = list.children[0].children.map((node) => node.textContent);
	assert.equal(texts[1], "First?");
	const shownList = list.children[0].children.find((node) => node.tagName === "ul");
	const shown = shownList.children.map((item) => item.children.map((part) => part.textContent));
	assert.deepEqual(shown, [["Goes ahead: ", "Yes"], ["Holds the ticket: ", "No"]]);
	assert.equal(list.children[0].children.filter((node) => node.tagName === "button").length, 1);
	await show(true, asks, older);
	assert.match(list.children[1].textContent, /Older tickets still wait on you/);
	for (const [signedIn, actions, title] of [
		[true, pending, "Nothing needs you"],
		[true, older, "No new question"],
		[false, older, "Sign in to see your question"],
	]) {
		await show(signedIn, [{ body: {} }], actions);
		assert.deepEqual([list.children.length, list.children[0].textContent], [1, title]);
	}
	const taps = [];
	const deciding = NeedsYou.create({ el, decideRule: (id, verb) => taps.push(`${verb} ${id}`) });
	const rule = (id, status) => ({ id, status, effect: "allow", action: "push", target: "app", said_at: 1 });
	deciding.render(list, { signedIn: true, rules: [rule("P1", "pending"), rule("P2", "active")] });
	for (const card of list.children)
		for (const node of card.children) if (node.tagName === "button") node.onclick();
	assert.deepEqual(taps, ["confirm P1", "revoke P1", "revoke P2"]);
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
