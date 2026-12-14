const test = require("node:test");
const assert = require("node:assert/strict");
const Actions = require("../workbench/static/youractions.js");

class Node {
	constructor(tag, text) {
		this.tagName = tag;
		this.textContent = text || "";
		this.children = [];
	}
	append(...nodes) {
		this.children.push(...nodes);
	}
	replaceChildren() {
		this.children = [];
	}
}

test("BENCH-145: user_action becomes numbered steps from markers or lines", () => {
	const cases = [
		[
			"1. Open Cloudflare 2. Add a CNAME 3) Save",
			["Open Cloudflare", "Add a CNAME", "Save"],
		],
		["1. Open Cloudflare\n2. Add a CNAME", ["Open Cloudflare", "Add a CNAME"]],
		[
			"Run `make deploy`\n- Check /readyz",
			["Run `make deploy`", "Check /readyz"],
		],
		["Grant access", ["Grant access"]],
		["", []],
	];
	for (const [text, steps] of cases)
		assert.deepEqual(Actions.splitSteps(text), steps, text);
});

test("BENCH-145: the lane lists each ticket with its steps and a done control that hands it back", () => {
	const marked = [];
	const lane = Actions.create({
		el: (tag, text) => new Node(tag, text),
		empty: (title) => new Node("div", title),
		openTask: () => {},
		markDone: (item) => marked.push(item.id),
	});
	const list = new Node("div");
	const item = {
		id: "APP-1",
		title: "DNS",
		reason: "Needs a record",
		user_action: "1. Open 2. Add",
		url: "",
	};
	lane.render(list, { items: [item], count: 1 });
	const card = list.children[0];
	const steps = card.children.find((node) => node.tagName === "ol");
	assert.deepEqual(
		steps.children.map((node) => node.textContent),
		["Open", "Add"],
	);
	card.children.at(-1).onclick();
	assert.deepEqual(marked, ["APP-1"]);
	lane.render(list, { items: [], count: 0 });
	assert.equal(list.children[0].textContent, "Nothing waiting on you");
	// BENCH-148: the lease sweep's requeue count shows above the lane.
	lane.render(list, { items: [], count: 0, requeued_last_day: 2 });
	assert.match(list.children[0].textContent, /^2 abandoned tickets/);
	assert.equal(list.children[1].textContent, "Nothing waiting on you");
});

test("BENCH-145: only http(s) blocker links become hrefs", () => {
	const cases = [
		["https://example.com/a", "https://example.com/a"],
		["http://example.com/", "http://example.com/"],
		["javascript:alert(1)", null],
		["data:text/html,x", null],
		["not a url", null],
		["", null],
	];
	for (const [input, expected] of cases) assert.equal(Actions.httpUrl(input), expected, input);
});
