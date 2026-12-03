import { register } from "node:module";
import factory, { closingAt, ddlLine, gaugeLine, parseDDL } from "../extensions/context-gauge.ts";

register(new URL("./typebox_shim.mjs", import.meta.url));

const RealDate = Date;
let now = RealDate.now();
globalThis.Date = class extends RealDate {
	constructor(...args) {
		super(...(args.length ? args : [now]));
	}
	static now() {
		return now;
	}
};

const [scenario, payload] = process.argv.slice(2);
const p = JSON.parse(payload || "{}");
const out = {};

if (p.now !== undefined) now = p.now;
if (scenario === "parse") {
	out.deadline = parseDDL(p.text, new Date(p.now));
} else if (scenario === "ddlLine") {
	out.line = ddlLine({ start: p.start, deadline: p.deadline }, p.now);
} else if (scenario === "closingAt") {
	out.at = closingAt({ start: p.start, deadline: p.deadline });
} else if (scenario === "line") {
	out.line = gaugeLine(p.tokens, p.contextWindow, new Date(), p.ddl ?? null);
} else if (scenario === "attach") {
	const handlers = {};
	const statuses = [];
	const tools = {};
	const pi = {
		on: (event, handler) => {
			handlers[event] = handler;
		},
		registerTool: (tool) => {
			tools[tool.name] = tool;
		},
	};
	await factory(pi);
	const results = [];
	let turn = 0;
	const sets = [];
	for (const step of p.steps) {
		now = step.now ?? RealDate.now();
		if ("set" in step) {
			const result = await tools.setDDL.execute("call", step.set === null ? {} : { deadline: step.set });
			sets.push(result.content[0].text);
			continue;
		}
		if (step.turnStart) {
			turn += 1;
			await handlers["turn_start"]?.({ type: "turn_start", turnIndex: turn, timestamp: 0 });
			continue;
		}
		if (step.compact) {
			await handlers["session_compact"]?.({ type: "session_compact", reason: "manual" });
			continue;
		}
		if (step.turnEnd) {
			await handlers["turn_end"]?.({ type: "turn_end", turnIndex: turn, timestamp: 0 }, step.ctx ?? { hasUI: true });
			continue;
		}
		const ctx = {
			hasUI: step.hasUI ?? false,
			getContextUsage: () =>
				step.usage === null ? undefined : { tokens: step.usage.tokens, contextWindow: step.usage.window, percent: step.usage.percent ?? null },
			ui: { setStatus: (_key, value) => statuses.push(value) },
		};
		const event = {
			isError: step.isError ?? false,
			content: step.content ?? [{ type: "text", text: "tool output" }],
			structuredContent: step.structuredContent,
		};
		const result = await handlers["tool_result"](event, ctx);
		results.push({
			appended: result ? result.content[result.content.length - 1].text : null,
			original: result ? result.content[0].text : null,
			structuredContent: result?.structuredContent ?? null,
		});
	}
	out.results = results;
	out.statuses = statuses;
	out.sets = sets;
}

console.log(JSON.stringify(out));
