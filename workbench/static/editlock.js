"use strict";
(function (root) {
	const claimedReason =
		"The working agent owns this task until it releases its claim.";
	function reasonFor(task) {
		if (task.claim_active) return claimedReason;
		return "";
	}
	function apply(doc, button, task) {
		const reason = reasonFor(task);
		button.disabled = Boolean(reason);
		if (!reason) return null;
		const note = doc.createElement("p");
		note.id = `edit-lock-reason-${task.id}`;
		note.className = "disabled-reason";
		note.textContent = reason;
		button.setAttribute("aria-describedby", note.id);
		return note;
	}
	const api = { reasonFor, apply };
	if (typeof module !== "undefined" && module.exports) module.exports = api;
	else root.WorkbenchEditLock = api;
})(globalThis);
