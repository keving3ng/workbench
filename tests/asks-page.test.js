// Regression: the asks page showed only its title because the server's
// Content-Security-Policy (script-src/style-src 'self') blocked inline script and style.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

const html = fs.readFileSync("workbench/static/asks.html", "utf8");
const server = fs.readFileSync("workbench/server.py", "utf8");

test("the asks page has no inline script or style, which the CSP blocks", () => {
	assert.equal(/<script(?![^>]*\bsrc=)/.test(html), false);
	assert.equal(/<style[\s>]/.test(html), false);
	assert.equal(/\sstyle="/.test(html), false);
});

test("every asset the asks page loads is served by the server", () => {
	const assets = [
		...html.matchAll(/(?:href|src)="\/([\w.-]+\.(?:css|js))"/g),
	].map((match) => match[1]);
	assert.ok(assets.includes("asks.js"));
	assert.ok(assets.includes("asks.css"));
	for (const name of assets) {
		assert.ok(server.includes(`'/${name}': '${name}'`), name);
	}
});
