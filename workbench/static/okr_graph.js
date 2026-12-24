const DAY_MS = 86400000;
const TREND_MIN_SAMPLES = 5;
const CHART = { width: 640, height: 220, pad: 28 };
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
				source: sourceText(row.recorded_at),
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
	const last = windowLength(span) - 1;
	return {
		start: { x: 0, y: intercept },
		end: { x: last, y: intercept + slope * last },
	};
}

function plotOffset(span, day) {
	const last = windowLength(span) - 1;
	return Math.min(Math.max(dayDifference(span.from, day), 0), last);
}

function xFor(span, day) {
	const last = windowLength(span) - 1;
	const offset = plotOffset(span, day);
	const fraction = last ? offset / last : 0.5;
	return CHART.pad + fraction * (CHART.width - 2 * CHART.pad);
}

function scaleFor(values, target) {
	const all = target === null ? values : [...values, target];
	const low = Math.min(...all);
	const span = Math.max(...all) - low || 1;
	return (value) =>
		CHART.height -
		CHART.pad -
		((value - low) / span) * (CHART.height - 2 * CHART.pad);
}

function svgElement(tag, attributes) {
	const node = document.createElementNS(SVG_NS, tag);
	for (const [name, value] of Object.entries(attributes))
		node.setAttribute(name, String(value));
	return node;
}

function polylineElement(points, span, y, className) {
	const coordinates = points
		.map((point) => `${xFor(span, point.day)},${y(point.value)}`)
		.join(" ");
	return svgElement("polyline", { points: coordinates, class: className });
}

function dotElement(point, part, span, y, readout, partClass) {
	const dot = svgElement("circle", {
		cx: xFor(span, point.day),
		cy: y(point.value),
		r: 4,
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

function drawPart(svg, part, chart, index, y, readout) {
	const partClass = `part-${index}`;
	if (part.target !== null) {
		svg.appendChild(svgElement("line", {
			x1: CHART.pad,
			x2: CHART.width - CHART.pad,
			y1: y(part.target),
			y2: y(part.target),
			class: `target ${partClass}`,
		}));
	}
	if (part.previous) {
		svg.appendChild(polylineElement(part.previous, chart.previousSpan, y, `previous ${partClass}`));
	}
	if (part.points.length) {
		svg.appendChild(polylineElement(part.points, chart.span, y, `current ${partClass}`));
	}
	if (part.trend) {
		svg.appendChild(svgElement("line", {
			x1: CHART.pad,
			x2: CHART.width - CHART.pad,
			y1: y(part.trend.start.y),
			y2: y(part.trend.end.y),
			class: `trend ${partClass}`,
		}));
	}
	for (const point of part.points) {
		svg.appendChild(dotElement(point, part, chart.span, y, readout, partClass));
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
	const y = scaleFor(chart.parts.flatMap(partValues), null);
	const svg = svgElement("svg", {
		viewBox: `0 0 ${CHART.width} ${CHART.height}`,
		class: "graph",
		role: "img",
	});
	chart.parts.forEach((part, index) => drawPart(svg, part, chart, index, y, readout));
	host.append(svg, readout);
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
		drawChart,
		median,
	};
}
