const test = require("node:test");
const assert = require("node:assert/strict");
const spend = require("../workbench/static/okr_spend.js");

test("BENCH-366: an unknown or partial spend total is never shown as free or complete", () => {
	assert.notEqual(spend.formatUsd(null), spend.formatUsd(0));
	const counted = { equivalent_usd: 30, paid_usd: 10, complete: false };
	assert.match(spend.comparisonText(counted), /^Of what was counted/);
	assert.match(spend.comparisonText({ ...counted, equivalent_usd: null }), /unknown/);
});
