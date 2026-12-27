"use strict";
(function (root) {
	const KINDS = ["day", "week", "month"];
	const SPLITS = ["source", "model"];
	const SPLIT_FIELD = { source: "by_source", model: "by_model" };
	const SPLIT_TITLE = { source: "By source", model: "By model" };
	const CURRENT_WORDS = {
		day: "Today so far",
		week: "This week so far",
		month: "This month so far",
	};
	const MONTHS = [
		"Jan",
		"Feb",
		"Mar",
		"Apr",
		"May",
		"Jun",
		"Jul",
		"Aug",
		"Sep",
		"Oct",
		"Nov",
		"Dec",
	];
	const LONG_MONTHS = [
		"January",
		"February",
		"March",
		"April",
		"May",
		"June",
		"July",
		"August",
		"September",
		"October",
		"November",
		"December",
	];
	const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
	const TOKEN_ROWS = [
		["input", "Input"],
		["output", "Output"],
		["cache_write", "Cache write"],
		["cache_read", "Cache read"],
	];
	const TOKEN_UNITS = [
		[1e9, "B"],
		[1e6, "M"],
		[1e3, "K"],
	];
	const COLOUR_SLOTS = 7;
	const OTHER = { id: "other", label: "Other models", slot: "other" };
	const UNKNOWN = "Unknown";
	const WHOLE_DOLLARS_FROM = 100;
	const PERCENT = 100;
	const SVG_NS = "http://www.w3.org/2000/svg";
	const FALLBACK_WIDTH = 640;
	const NARROW_WIDTH = 420;
	const CHART_HEIGHT = { narrow: 190, wide: 240 };
	const MARGIN = { top: 12, right: 8, bottom: 24 };
	const TICK_LETTER_WIDTH = 7;
	const TICK_GAP = 10;
	const VALUE_STEPS = 4;
	const ROUND_STEPS = [1, 2, 5, 10];
	const BAR_SHARE = 0.7;
	const MAX_BAR_WIDTH = 28;
	const MIN_BAR_WIDTH = 2;
	const PAID_OVERHANG = 2;
	const DATE_LABEL_WIDTH = 56;
	const CORNER = 3;
	const TIP_HALF_WIDTH = 86;
	const state = {
		report: null,
		kind: "month",
		split: "source",
		index: 0,
		drawnWidth: null,
	};

	function formatUsd(usd) {
		if (usd === null || usd === undefined) return UNKNOWN;
		const digits = Math.abs(usd) >= WHOLE_DOLLARS_FROM ? 0 : 2;
		return `$${usd.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
	}

	function formatTokens(count) {
		const unit = TOKEN_UNITS.find(([size]) => count >= size);
		if (!unit) return String(count);
		return `${(count / unit[0]).toFixed(1)}${unit[1]}`;
	}

	function dayParts(day) {
		const date = new Date(`${day}T00:00:00Z`);
		return {
			weekday: WEEKDAYS[date.getUTCDay()],
			date: date.getUTCDate(),
			month: date.getUTCMonth(),
			year: date.getUTCFullYear(),
		};
	}

	function shortDay(day) {
		const parts = dayParts(day);
		return `${parts.date} ${MONTHS[parts.month]}`;
	}

	function weekLabel(period) {
		const start = dayParts(period.start);
		const end = dayParts(period.end);
		if (start.month === end.month)
			return `${start.date} to ${shortDay(period.end)}`;
		return `${shortDay(period.start)} to ${shortDay(period.end)}`;
	}

	function periodLabel(kind, period) {
		const start = dayParts(period.start);
		if (kind === "day") return `${start.weekday} ${shortDay(period.start)}`;
		if (kind === "week") return weekLabel(period);
		return `${LONG_MONTHS[start.month]} ${start.year}`;
	}

	function isCurrent(period, today) {
		return period.end >= today;
	}

	function periodTitle(kind, period, today) {
		const label = periodLabel(kind, period);
		return isCurrent(period, today)
			? `${CURRENT_WORDS[kind]} · ${label}`
			: label;
	}

	function tickLabel(kind, period) {
		if (kind === "month") return MONTHS[dayParts(period.start).month];
		return shortDay(period.start);
	}

	function rankedModels(report) {
		const totals = new Map();
		for (const period of report.periods.month) {
			for (const [model, usd] of Object.entries(period.by_model))
				totals.set(model, (totals.get(model) ?? 0) + usd);
		}
		return [...totals]
			.sort((left, right) => right[1] - left[1])
			.map(([model]) => model);
	}

	function seriesFor(report, split) {
		if (split === "source")
			return report.sources.map((source, slot) => ({
				id: source.id,
				label: source.label,
				slot,
			}));
		const models = rankedModels(report).slice(0, COLOUR_SLOTS);
		return [
			...models.map((model, slot) => ({ id: model, label: model, slot })),
			OTHER,
		];
	}

	function stackFor(period, split, series) {
		const known = new Map(
			series.map((entry) => [entry.id, { ...entry, usd: 0 }]),
		);
		for (const [name, usd] of Object.entries(period[SPLIT_FIELD[split]])) {
			(known.get(name) ?? known.get(OTHER.id)).usd += usd;
		}
		return [...known.values()].filter((entry) => entry.usd > 0);
	}

	function breakdownRows(period, split, series) {
		const slots = new Map(series.map((entry) => [entry.id, entry]));
		return Object.entries(period[SPLIT_FIELD[split]]).map(([name, usd]) => ({
			label: slots.get(name)?.label ?? name,
			slot: slots.get(name)?.slot ?? OTHER.slot,
			usd,
			share: period.equivalent_usd
				? Math.round((usd / period.equivalent_usd) * PERCENT)
				: null,
		}));
	}

	function shareText(share) {
		if (share === null) return "";
		return share < 1 ? "under 1%" : `${share}%`;
	}

	function comparisonText(period) {
		if (period.equivalent_usd === null)
			return "List price is unknown for this period: nothing with a price was recorded.";
		if (!period.paid_usd) return "Nothing was paid in this period.";
		const ratio = period.equivalent_usd / period.paid_usd;
		const size =
			ratio >= 1
				? `${ratio.toFixed(1)} times`
				: `${Math.round(ratio * PERCENT)}% of`;
		const lead = period.complete
			? "List price is"
			: "Of what was counted, list price is";
		return `${lead} ${size} what you paid.`;
	}

	function valueTicks(highest) {
		const rough = (highest || 1) / VALUE_STEPS;
		const magnitude = 10 ** Math.floor(Math.log10(rough));
		const step =
			magnitude * ROUND_STEPS.find((round) => round * magnitude >= rough);
		const count = Math.ceil((highest || 1) / step);
		return Array.from({ length: count + 1 }, (_, index) => index * step);
	}

	function tickText(value, step) {
		if (step < 1) return `$${value.toFixed(2)}`;
		return `$${value.toLocaleString("en-US")}`;
	}

	function element(tag, className, text) {
		const node = document.createElement(tag);
		if (className) node.className = className;
		if (text !== undefined) node.textContent = text;
		return node;
	}

	function shape(tag, attributes) {
		const node = document.createElementNS(SVG_NS, tag);
		for (const [name, value] of Object.entries(attributes))
			node.setAttribute(name, String(value));
		return node;
	}

	function byId(id) {
		return document.getElementById(id);
	}

	function shownPeriods() {
		return state.report.periods[state.kind];
	}

	function selectedPeriod() {
		return shownPeriods()[state.index];
	}

	function figure(label, value, note) {
		const box = element("div", "spend-figure");
		box.append(
			element("div", "spend-figure-label", label),
			element("div", "spend-figure-value", value),
		);
		box.append(element("div", "spend-figure-note", note));
		return box;
	}

	function paidNote(period) {
		if (!period.paid.length) return "Nothing paid in this period.";
		const items = period.paid
			.map((item) => `${item.name} ${formatUsd(item.usd)}`)
			.join(" · ");
		return `${items}. Plan prices are assumed, not read from bills.`;
	}

	function renderHeadline(period) {
		const listNote =
			period.equivalent_usd === null
				? "Not $0: nothing with a price was recorded."
				: "What this use would cost. Not a bill.";
		byId("spend-headline").replaceChildren(
			figure("At API list price", formatUsd(period.equivalent_usd), listNote),
			figure("What you paid", formatUsd(period.paid_usd), paidNote(period)),
		);
		byId("spend-compare").textContent = comparisonText(period);
	}

	function renderGaps(period) {
		const box = byId("spend-gaps");
		box.className = period.complete ? "spend-gaps complete" : "spend-gaps";
		if (period.complete) {
			box.replaceChildren(
				element("strong", "", "✓ Complete"),
				element(
					"span",
					"",
					" Every source we measure reported for this period.",
				),
			);
			return;
		}
		const list = element("ul");
		for (const gap of period.gaps) list.append(element("li", "", gap));
		box.replaceChildren(
			element("strong", "", "◐ Not complete"),
			element("span", "", " The list price total leaves things out:"),
			list,
		);
	}

	function chartSize(host) {
		const width = host.clientWidth || FALLBACK_WIDTH;
		return {
			width,
			height: width < NARROW_WIDTH ? CHART_HEIGHT.narrow : CHART_HEIGHT.wide,
		};
	}

	function chartScale(periods, size) {
		const highest = Math.max(
			...periods.map((period) =>
				Math.max(period.equivalent_usd ?? 0, period.paid_usd),
			),
		);
		const ticks = valueTicks(highest);
		const step = ticks[1];
		const top = ticks[ticks.length - 1];
		const left =
			Math.max(...ticks.map((tick) => tickText(tick, step).length)) *
				TICK_LETTER_WIDTH +
			TICK_GAP;
		const plotHeight = size.height - MARGIN.top - MARGIN.bottom;
		const band = (size.width - left - MARGIN.right) / periods.length;
		return {
			ticks,
			step,
			left,
			band,
			floor: MARGIN.top + plotHeight,
			barWidth: Math.max(
				MIN_BAR_WIDTH,
				Math.min(MAX_BAR_WIDTH, band * BAR_SHARE),
			),
			y: (usd) => MARGIN.top + plotHeight * (1 - usd / top),
			centre: (slot) => left + band * (slot + 1 / 2),
		};
	}

	function drawValueAxis(svg, scale, width) {
		for (const tick of scale.ticks) {
			const y = scale.y(tick);
			svg.append(
				shape("line", {
					class: tick ? "spend-gridline" : "spend-baseline",
					x1: scale.left,
					x2: width - MARGIN.right,
					y1: y,
					y2: y,
				}),
			);
			const label = shape("text", {
				class: "spend-value-tick",
				x: scale.left - TICK_GAP,
				y,
			});
			label.textContent = tickText(tick, scale.step);
			svg.append(label);
		}
	}

	function drawDateAxis(svg, scale, columns, width) {
		const every = Math.ceil(
			columns.length / Math.max(2, Math.floor(width / DATE_LABEL_WIDTH)),
		);
		columns.forEach((period, slot) => {
			if ((columns.length - 1 - slot) % every) return;
			const label = shape("text", {
				class: "spend-date-tick",
				x: Math.min(scale.centre(slot), width - DATE_LABEL_WIDTH / 2),
				y: scale.floor + MARGIN.bottom - TICK_GAP / 2,
			});
			label.textContent = tickLabel(state.kind, period);
			svg.append(label);
		});
	}

	function roundedTop(x, y, width, height) {
		const corner = Math.min(CORNER, width / 2, height);
		return (
			`M${x},${y + height} V${y + corner} Q${x},${y} ${x + corner},${y} H${x + width - corner} ` +
			`Q${x + width},${y} ${x + width},${y + corner} V${y + height} Z`
		);
	}

	function drawStack(group, stack, x, scale) {
		let total = 0;
		stack.forEach((entry, position) => {
			const top = scale.y(total + entry.usd);
			const height = scale.y(total) - top;
			total += entry.usd;
			const classes = `spend-fill spend-slot-${entry.slot}`;
			const isTop = position === stack.length - 1;
			group.append(
				isTop
					? shape("path", {
							class: classes,
							d: roundedTop(x, top, scale.barWidth, height),
						})
					: shape("rect", {
							class: classes,
							x,
							y: top,
							width: scale.barWidth,
							height,
						}),
			);
		});
	}

	function drawUnknown(group, period, x, scale) {
		const mark = shape("text", {
			class: "spend-unknown",
			x,
			y: scale.y(period.paid_usd) - TICK_GAP / 2,
		});
		mark.textContent = "?";
		group.append(mark);
	}

	function drawPaid(group, period, centre, scale) {
		const reach = scale.barWidth / 2 + PAID_OVERHANG;
		const y = scale.y(period.paid_usd);
		group.append(
			shape("line", {
				class: "spend-paid",
				x1: centre - reach,
				x2: centre + reach,
				y1: y,
				y2: y,
			}),
		);
	}

	function columnClasses(period, index) {
		const classes = ["spend-col"];
		if (!period.complete) classes.push("incomplete");
		if (index === state.index) classes.push("selected");
		return classes.join(" ");
	}

	function showTip(period, centre, width) {
		const tip = byId("spend-tip");
		const lines = [
			element("strong", "", periodLabel(state.kind, period)),
			element("span", "", `List price ${formatUsd(period.equivalent_usd)}`),
			element("span", "", `Paid ${formatUsd(period.paid_usd)}`),
		];
		if (!period.complete)
			lines.push(element("span", "spend-tip-gap", "◐ Not complete"));
		tip.replaceChildren(...lines);
		tip.style.left = `${Math.max(TIP_HALF_WIDTH, Math.min(width - TIP_HALF_WIDTH, centre))}px`;
		tip.hidden = false;
	}

	function hideTip() {
		byId("spend-tip").hidden = true;
	}

	function drawColumn(svg, period, slot, scale, context) {
		const index = context.count - 1 - slot;
		const centre = scale.centre(slot);
		const group = shape("g", { class: columnClasses(period, index) });
		group.append(
			shape("rect", {
				class: "spend-hit",
				x: centre - scale.band / 2,
				y: MARGIN.top,
				width: scale.band,
				height: scale.floor - MARGIN.top,
			}),
		);
		if (period.equivalent_usd === null) drawUnknown(group, period, centre, scale);
		else
			drawStack(
				group,
				stackFor(period, state.split, context.series),
				centre - scale.barWidth / 2,
				scale,
			);
		drawPaid(group, period, centre, scale);
		group.addEventListener("pointerenter", () =>
			showTip(period, centre, context.width),
		);
		group.addEventListener("pointerleave", hideTip);
		group.addEventListener("click", () => selectIndex(index));
		svg.append(group);
	}

	function drawChart(series) {
		const host = byId("spend-chart");
		const size = chartSize(host);
		state.drawnWidth = host.clientWidth;
		const columns = [...shownPeriods()].reverse();
		const scale = chartScale(columns, size);
		const svg = shape("svg", {
			class: "spend-svg",
			viewBox: `0 0 ${size.width} ${size.height}`,
			role: "img",
		});
		svg.setAttribute(
			"aria-label",
			`List price and paid for each ${state.kind}. The same figures are in the tables below.`,
		);
		drawValueAxis(svg, scale, size.width);
		drawDateAxis(svg, scale, columns, size.width);
		const context = { count: columns.length, series, width: size.width };
		columns.forEach((period, slot) =>
			drawColumn(svg, period, slot, scale, context),
		);
		host.replaceChildren(svg);
		hideTip();
	}

	function legendItem(className, text) {
		const item = element("li");
		item.append(element("span", className), text);
		return item;
	}

	function renderLegend(series) {
		const periods = shownPeriods();
		const used = new Set(
			periods.flatMap((period) =>
				stackFor(period, state.split, series).map((entry) => entry.id),
			),
		);
		const items = series
			.filter((entry) => used.has(entry.id))
			.map((entry) =>
				legendItem(`spend-swatch spend-slot-${entry.slot}`, entry.label),
			);
		items.push(legendItem("spend-paid-key", "What you paid"));
		if (periods.some((period) => !period.complete))
			items.push(
				legendItem("spend-swatch spend-faded", "Faded bar: not complete"),
			);
		if (periods.some((period) => period.equivalent_usd === null))
			items.push(legendItem("spend-unknown-key", "List price unknown"));
		byId("spend-legend").replaceChildren(...items);
	}

	function tableRow(cells, className) {
		const row = element("tr", className);
		cells.forEach((cell, position) => {
			const node = element(position ? "td" : "th");
			node.append(...[cell].flat());
			if (!position) node.scope = "row";
			row.append(node);
		});
		return row;
	}

	function tableOf(caption, headings, rows) {
		const table = element("table", "spend-table");
		table.append(element("caption", "", caption));
		const head = element("tr");
		for (const heading of headings) head.append(element("th", "", heading));
		const top = element("thead");
		top.append(head);
		const body = element("tbody");
		body.append(...rows);
		table.append(top, body);
		return table;
	}

	function renderBreakdown(period, series) {
		const rows = breakdownRows(period, state.split, series).map((row) =>
			tableRow([
				[element("span", `spend-swatch spend-slot-${row.slot}`), row.label],
				formatUsd(row.usd),
				shareText(row.share),
			]),
		);
		if (!rows.length)
			rows.push(tableRow(["Nothing with a price was recorded.", UNKNOWN, ""]));
		else
			rows.push(
				tableRow(
					[
						period.complete ? "Total" : "Total counted",
						formatUsd(period.equivalent_usd),
						"",
					],
					"total",
				),
			);
		byId("spend-breakdown").replaceChildren(
			tableOf(
				`${SPLIT_TITLE[state.split]}, at list price`,
				["", "List price", "Share"],
				rows,
			),
		);
	}

	function renderTokens(period) {
		const rows = TOKEN_ROWS.map(([kind, label]) => {
			const amount = element("span", "", formatTokens(period.tokens[kind]));
			amount.title = period.tokens[kind].toLocaleString("en-US");
			return tableRow([label, amount]);
		});
		const note = element(
			"p",
			"spend-note",
			"Cache write is prompt text saved for reuse. Cache read is that saved text used again, at a much lower price.",
		);
		byId("spend-tokens").replaceChildren(
			tableOf("Tokens", ["", "Tokens"], rows),
			note,
		);
	}

	function syncSwitches() {
		for (const button of document.querySelectorAll("#spend-kind button")) {
			button.setAttribute(
				"aria-pressed",
				String(button.dataset.kind === state.kind),
			);
		}
		for (const button of document.querySelectorAll("#spend-split button")) {
			button.setAttribute(
				"aria-pressed",
				String(button.dataset.split === state.split),
			);
		}
		byId("spend-earlier").disabled = state.index >= shownPeriods().length - 1;
		byId("spend-later").disabled = state.index <= 0;
	}

	function render() {
		const period = selectedPeriod();
		const series = seriesFor(state.report, state.split);
		byId("spend-period-title").textContent = periodTitle(
			state.kind,
			period,
			state.report.today,
		);
		renderHeadline(period);
		renderGaps(period);
		drawChart(series);
		renderLegend(series);
		renderBreakdown(period, series);
		renderTokens(period);
		syncSwitches();
	}

	function selectIndex(index) {
		state.index = index;
		render();
	}

	function renderFixedParts(report) {
		const missing = byId("spend-not-measured");
		missing.replaceChildren(
			...report.not_measured.map((line) => element("li", "", line)),
		);
		const rules = [
			report.rules.equivalent,
			report.rules.paid,
			`Days are ${report.timezone} days. Prices checked ${shortDay(report.prices.checked_on)}.`,
		];
		byId("spend-rules").replaceChildren(
			...rules.map((line) => element("p", "", line)),
		);
	}

	function wireControls() {
		for (const button of document.querySelectorAll("#spend-kind button")) {
			button.addEventListener("click", () => {
				state.kind = button.dataset.kind;
				selectIndex(0);
			});
		}
		for (const button of document.querySelectorAll("#spend-split button")) {
			button.addEventListener("click", () => {
				state.split = button.dataset.split;
				render();
			});
		}
		byId("spend-earlier").addEventListener("click", () =>
			selectIndex(state.index + 1),
		);
		byId("spend-later").addEventListener("click", () =>
			selectIndex(state.index - 1),
		);
		byId("spend-retry").addEventListener("click", () => {
			loadSpend();
		});
		root.addEventListener("resize", () => {
			if (state.report && byId("spend-chart").clientWidth !== state.drawnWidth)
				render();
		});
	}

	async function loadSpend() {
		const status = byId("spend-status");
		status.textContent = "Loading…";
		const answer = await root.WorkbenchConnection.readWorkbench("/okr/spend");
		byId("spend-retry").hidden = answer.loaded;
		if (!answer.loaded) {
			status.textContent = answer.denied
				? "Sign in to Workbench to see spend."
				: "Could not load spend. Press Retry to try again.";
			return;
		}
		state.report = answer.result;
		status.hidden = true;
		byId("spend-body").hidden = false;
		renderFixedParts(state.report);
		render();
	}

	const api = {
		KINDS,
		SPLITS,
		formatUsd,
		formatTokens,
		periodLabel,
		periodTitle,
		seriesFor,
		stackFor,
		breakdownRows,
		comparisonText,
		valueTicks,
	};
	if (typeof module !== "undefined" && module.exports) module.exports = api;
	if (root.document?.getElementById("spend")) {
		wireControls();
		loadSpend();
	}
})(typeof window === "undefined" ? globalThis : window);
