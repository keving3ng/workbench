const DAY_MS = 86400000;
const TREND_MIN_SAMPLES = 5;
const FALLBACK_WIDTH = 640;
const NARROW_WIDTH = 420;
const NARROW_CHART = { height: 190 };
const WIDE_CHART = { height: 250 };
const MARGIN = { top: 32, right: 14, bottom: 40 };
const MAX_DATES = 5;
const MIN_DATES = 2;
const DATE_GAP = 24;
const TICK_LETTER_WIDTH = 7;
const TICK_GAP = 8;
const VALUE_STEPS = 5;
const ROUND_STEPS = [1, 2, 5, 10];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const TARGET_LABEL_RISE = 5;
const TARGET_LABEL_DROP = 14;
const TARGET_LABEL_ROOM = 24;
const SVG_NS = "http://www.w3.org/2000/svg";

function shiftDay(day, offset) {
	return new Date(Date.parse(`${day}T00:00:00Z`) + offset * DAY_MS)
		.toISOString()
		.slice(0, 10);
}

function dayDifference(from, to) {
	return Math.round(
		(Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / DAY_MS,
	);
}

function windowLength(span) {
	return dayDifference(span.from, span.to) + 1;
}

function windowEndingOn(endDay, days) {
	return { from: shiftDay(endDay, 1 - days), to: endDay };
}

function previousWindowOf(span) {
	const length = windowLength(span);
	return { from: shiftDay(span.from, -length), to: shiftDay(span.to, -length) };
}

function sourceText(recordedAt) {
	return `recorded ${new Date(recordedAt * 1000).toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

function dailyPoints(historyRows) {
	const byDay = new Map();
	for (const row of historyRows) {
		if (row.value !== null)
			byDay.set(row.day, {
				day: row.day,
				value: row.value,
				source: row.live ? "worked out live" : sourceText(row.recorded_at),
			});
	}
	return [...byDay.values()];
}

function pointsInWindow(points, span) {
	return points.filter(
		(point) => point.day >= span.from && point.day <= span.to,
	);
}

function weekStart(day) {
	const mondayFirst = (new Date(`${day}T00:00:00Z`).getUTCDay() + 6) % 7;
	return shiftDay(day, -mondayFirst);
}

function median(values) {
	const sorted = [...values].sort((a, b) => a - b);
	const middle = Math.floor(sorted.length / 2);
	const exact = sorted.length % 2
		? sorted[middle]
		: (sorted[middle - 1] + sorted[middle]) / 2;
	return Math.round(exact * 100) / 100;
}

function groupPoints(points, grouping) {
	if (grouping === "day") return points;
	const weeks = new Map();
	for (const point of points) {
		const start = weekStart(point.day);
		weeks.set(start, [...(weeks.get(start) ?? []), point]);
	}
	return [...weeks].map(([day, members]) => ({
		day,
		value: median(members.map((member) => member.value)),
		source: `median of ${members.length} sample${members.length === 1 ? "" : "s"}`,
	}));
}

function trendline(points, span) {
	if (points.length < TREND_MIN_SAMPLES) return null;
	const xs = points.map((point) => plotOffset(span, point.day));
	const ys = points.map((point) => point.value);
	const meanX = xs.reduce((sum, x) => sum + x, 0) / xs.length;
	const meanY = ys.reduce((sum, y) => sum + y, 0) / ys.length;
	let covariance = 0;
	let variance = 0;
	xs.forEach((x, index) => {
		covariance += (x - meanX) * (ys[index] - meanY);
		variance += (x - meanX) ** 2;
	});
	const slope = variance ? covariance / variance : 0;
	const intercept = meanY - slope * meanX;
	const [first, last] = [Math.min(...xs), Math.max(...xs)];
	return {
		start: { x: first, y: intercept + slope * first },
		end: { x: last, y: intercept + slope * last },
	};
}

function plotOffset(span, day) {
	const last = windowLength(span) - 1;
	return Math.min(Math.max(dayDifference(span.from, day), 0), last);
}

function roundStep(range) {
	const rough = range / VALUE_STEPS;
	const power = 10 ** Math.floor(Math.log10(rough));
	return power * ROUND_STEPS.find((step) => step * power >= rough * (1 - Number.EPSILON));
}

function valueTicks(values, smallestStep) {
	const flat = Math.min(...values) === Math.max(...values);
	const covered = flat ? [0, values[0] || 1] : values;
	const low = Math.min(...covered);
	const high = Math.max(...covered);
	const step = Math.max(roundStep(high - low), smallestStep);
	const decimals = Math.max(0, -Math.floor(Math.log10(step)));
	const first = Math.floor(low / step);
	const last = Math.ceil(high / step);
	return Array.from({ length: last - first + 1 }, (_, index) => Number(((first + index) * step).toFixed(decimals)));
}

function datesThatFit(frame, span) {
	const longest = Math.max(dateText(span.from, span).length, dateText(span.to, span).length);
	const room = Math.floor((frame.right - frame.left) / (longest * TICK_LETTER_WIDTH + DATE_GAP));
	return Math.min(Math.max(room, MIN_DATES), MAX_DATES);
}

function dateTicks(span, wanted) {
	const last = windowLength(span) - 1;
	const count = Math.min(wanted, last + 1);
	if (count === 1) return [span.from];
	return Array.from({ length: count }, (_, index) => shiftDay(span.from, Math.round((index * last) / (count - 1))));
}

function dateText(day, span) {
	const [year, month, date] = day.split("-").map(Number);
	const text = `${MONTHS[month - 1]} ${date}`;
	return span.from.slice(0, 4) === span.to.slice(0, 4) ? text : `${text}, ${year}`;
}

function frameFor(hostWidth, ticks) {
	const width = hostWidth || FALLBACK_WIDTH;
	const { height } = width < NARROW_WIDTH ? NARROW_CHART : WIDE_CHART;
	const longestTick = Math.max(...ticks.map((tick) => String(tick).length));
	return {
		width,
		height,
		left: longestTick * TICK_LETTER_WIDTH + 2 * TICK_GAP,
		right: width - MARGIN.right,
		top: MARGIN.top,
		bottom: height - MARGIN.bottom,
	};
}

function scalesFor(frame, ticks) {
	const low = ticks[0];
	const range = ticks[ticks.length - 1] - low;
	return {
		x: (span, day) => {
			const last = windowLength(span) - 1;
			const fraction = last ? plotOffset(span, day) / last : 0.5;
			return frame.left + fraction * (frame.right - frame.left);
		},
		y: (value) => frame.bottom - ((value - low) / range) * (frame.bottom - frame.top),
	};
}

function svgElement(tag, attributes) {
	const node = document.createElementNS(SVG_NS, tag);
	for (const [name, value] of Object.entries(attributes))
		node.setAttribute(name, String(value));
	return node;
}

function textElementAt(text, x, y, className) {
	const node = svgElement("text", { x, y, class: className });
	node.textContent = text;
	return node;
}

function polylineElement(points, span, scales, className) {
	const coordinates = points
		.map((point) => `${scales.x(span, point.day)},${scales.y(point.value)}`)
		.join(" ");
	return svgElement("polyline", { points: coordinates, class: className });
}

function dotElement(point, part, span, scales, readout, partClass) {
	const dot = svgElement("circle", {
		cx: scales.x(span, point.day),
		cy: scales.y(point.value),
		r: 3.5,
		class: `dot ${partClass}`,
		tabindex: 0,
	});
	const text = `${part.name} · ${point.day} · ${part.label(point.value)} · ${point.source}`;
	for (const event of ["mouseenter", "focus", "click"]) {
		dot.addEventListener(event, () => {
			readout.textContent = text;
		});
	}
	return dot;
}

function partValues(part) {
	const values = [...part.points, ...(part.previous ?? [])].map((point) => point.value);
	if (part.target !== null) values.push(part.target);
	if (part.trend) values.push(part.trend.start.y, part.trend.end.y);
	return values;
}

function levelLine(frame, y1, y2, className) {
	return svgElement("line", { x1: frame.left, x2: frame.right, y1, y2, class: className });
}

function drawValueAxis(svg, frame, scales, ticks, title) {
	for (const tick of ticks) {
		const level = scales.y(tick);
		svg.append(
			levelLine(frame, level, level, "gridline"),
			textElementAt(String(tick), frame.left - TICK_GAP, level, "tick value-tick"),
		);
	}
	svg.append(
		svgElement("line", { x1: frame.left, x2: frame.left, y1: frame.top, y2: frame.bottom, class: "axis" }),
		textElementAt(title, TICK_GAP / 2, TICK_GAP, "axis-title value-title"),
	);
}

function dateTickPlace(index, count) {
	if (count === 1) return "middle";
	if (index === 0) return "first";
	return index === count - 1 ? "last" : "middle";
}

function drawDateAxis(svg, frame, scales, span) {
	const days = dateTicks(span, datesThatFit(frame, span));
	svg.append(levelLine(frame, frame.bottom, frame.bottom, "axis"));
	days.forEach((day, index) => {
		const x = scales.x(span, day);
		svg.append(
			svgElement("line", { x1: x, x2: x, y1: frame.bottom, y2: frame.bottom + TICK_GAP / 2, class: "axis" }),
			textElementAt(dateText(day, span), x, frame.bottom + 2 * TICK_GAP, `tick date-tick ${dateTickPlace(index, days.length)}`),
		);
	});
	svg.append(textElementAt("Date", (frame.left + frame.right) / 2, frame.height - TICK_GAP / 2, "axis-title date-title"));
}

function drawTargetLabels(svg, frame, scales, parts) {
	const highestFirst = parts
		.filter((part) => part.target !== null)
		.map((part) => ({ part, level: scales.y(part.target) }))
		.sort((a, b) => a.level - b.level);
	let previousY = Number.NEGATIVE_INFINITY;
	for (const { part, level } of highestFirst) {
		const aboveLine = level - TARGET_LABEL_RISE;
		const crowded = aboveLine - previousY < TARGET_LABEL_ROOM;
		const y = crowded ? Math.max(level, previousY) + TARGET_LABEL_DROP : aboveLine;
		const text = `${part.shortName} target ${part.label(part.target)}`.trim();
		svg.append(textElementAt(text, frame.left + TICK_GAP, y, `target-label part-${part.slot}`));
		previousY = y;
	}
}

function lineKey(parts) {
	const kinds = [
		["recorded", "Recorded", true],
		["target", "Target", parts.some((part) => part.target !== null)],
		["trend", "Trend", parts.some((part) => part.trend)],
		["previous", "Previous period", parts.some((part) => part.previous?.length)],
	];
	const key = document.createElement("p");
	key.className = "line-key";
	for (const [kind, text] of kinds.filter(([, , drawn]) => drawn)) {
		const item = document.createElement("span");
		item.className = kind;
		item.textContent = text;
		key.append(item);
	}
	return key;
}

function drawPart(svg, part, chart, plot) {
	const { frame, scales, readout } = plot;
	const partClass = `part-${part.slot}`;
	if (part.target !== null) {
		svg.append(levelLine(frame, scales.y(part.target), scales.y(part.target), `target ${partClass}`));
	}
	if (part.previous) {
		svg.append(polylineElement(part.previous, chart.previousSpan, scales, `previous ${partClass}`));
	}
	if (part.points.length) {
		svg.append(polylineElement(part.points, chart.span, scales, `current ${partClass}`));
	}
	if (part.trend) {
		const { start, end } = part.trend;
		svg.append(svgElement("line", {
			x1: scales.x(chart.span, shiftDay(chart.span.from, start.x)),
			x2: scales.x(chart.span, shiftDay(chart.span.from, end.x)),
			y1: scales.y(start.y),
			y2: scales.y(end.y),
			class: `trend ${partClass}`,
		}));
	}
	for (const point of part.points) {
		svg.append(dotElement(point, part, chart.span, scales, readout, partClass));
	}
}

function drawChart(host, chart) {
	host.replaceChildren();
	if (chart.parts.every((part) => part.points.length === 0)) {
		host.textContent = "No recordings in this range.";
		return;
	}
	const readout = document.createElement("p");
	readout.className = "graph-readout";
	const ticks = valueTicks(chart.parts.flatMap(partValues), chart.smallestStep);
	const frame = frameFor(host.clientWidth, ticks);
	const scales = scalesFor(frame, ticks);
	const svg = svgElement("svg", {
		viewBox: `0 0 ${frame.width} ${frame.height}`,
		class: "graph",
		role: "img",
		"aria-label": `${chart.valueTitle} by date`,
	});
	drawValueAxis(svg, frame, scales, ticks, chart.valueTitle);
	drawDateAxis(svg, frame, scales, chart.span);
	drawTargetLabels(svg, frame, scales, chart.parts);
	for (const part of chart.parts) drawPart(svg, part, chart, { frame, scales, readout });
	host.append(svg, lineKey(chart.parts), readout);
}

if (typeof module !== "undefined" && module.exports) {
	module.exports = {
		shiftDay,
		windowEndingOn,
		previousWindowOf,
		dailyPoints,
		pointsInWindow,
		groupPoints,
		trendline,
		valueTicks,
		drawChart,
		median,
	};
}
