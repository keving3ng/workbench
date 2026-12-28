const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

test("BENCH-309: the Asks page shows each option's effect from its field, ahead of its label", () => {
	const element = () => ({ textContent: "", children: [], append(...nodes) { this.children = nodes; } });
	const page = { document: { getElementById: element, createElement: element }, fetch: () => new Promise(() => {}) };
	vm.runInNewContext(fs.readFileSync("workbench/static/asks.js", "utf8"), page);
	const options = [{ label: "Yes", effect: "proceed" }, { label: "Goes ahead: later", effect: "refuse" }, { label: "Old" }];
	const card = page.questionCard({ body: { what: "w", why: "y", recommendation: "r", options } });
	const list = card.children[3].children.map((item) => item.children.map((part) => part.textContent).join("|"));
	assert.equal(list.join(" "), "Goes ahead: |Yes Holds the ticket: |Goes ahead: later |Old");
});
