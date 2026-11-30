import { pathToFileURL } from "node:url";

const source = process.argv[2] ?? new URL("../extensions/thinking-effort.ts", import.meta.url).pathname;
const effort = await import(pathToFileURL(source).href);

const model = (over = {}) => ({ id: "zcode/GLM-5.4", provider: "magpie", api: "anthropic-messages", reasoning: true, thinkingLevelMap: { low: "low", high: "high", max: "max", xhigh: null }, ...over });
const budget = (tokens) => ({ model: "zcode/GLM-5.4", thinking: { type: "enabled", budget_tokens: tokens, display: "summarized" }, max_tokens: 128000 });
const lifted = (display = "summarized") => ({ model: "zcode/GLM-5.4", thinking: { type: "adaptive", display }, output_config: { effort: "max" }, max_tokens: 128000 });

const out = {
	budgetedAs: ["xhigh", "max", "high", "off", undefined, 7].map(effort.budgetedAs),
	budgetOf: [effort.budgetOf(undefined, "high"), effort.budgetOf({ high: 32768 }, "high"), effort.budgetOf({}, "low")],
	declared: [
		effort.declaredEffort(model(), "max"),
		effort.declaredEffort(model(), "xhigh"),
		effort.declaredEffort(model(), "high"),
		effort.declaredEffort(model({ api: "openai-completions" }), "max"),
		effort.declaredEffort(model({ reasoning: false }), "max"),
		effort.declaredEffort(model({ thinkingLevelMap: undefined }), "max"),
		effort.declaredEffort(undefined, "max"),
	],
	asEffort: [
		effort.asEffort(budget(16384), "max", 16384),
		effort.asEffort(budget(2048), "max", 16384),
		effort.asEffort({ ...budget(16384), output_config: { effort: "low" } }, "max", 16384),
		effort.asEffort({ model: "zcode/GLM-5.4", thinking: { type: "disabled" } }, "max", 16384),
		effort.asEffort("text", "max", 16384),
	],
};

let handler;
const settings = {};
await effort.default({
	on: (event, registered) => {
		out.event = event;
		handler = registered;
	},
	getSettings: () => settings,
});
const ctx = (current, level) => ({ model: current, thinkingLevel: level });
const send = (payload, current = model(), level = "max") => handler({ type: "before_provider_request", payload }, ctx(current, level));
const original = budget(16384);
out.wired = {
	max: send(original),
	untouched: original.thinking.type,
	otherModel: send({ ...budget(16384), model: "zcode/GLM-5.3" }),
	customBudget: (settings.thinkingBudgets = { high: 32768 }, send(budget(32768))),
	customBudgetMismatch: send(budget(16384)),
	defaultBudgetAgain: (settings.thinkingBudgets = undefined, send(budget(16384))),
	high: send(budget(16384), model(), "high"),
	off: send(budget(2048), model(), "off"),
	noCurrentModel: handler({ type: "before_provider_request", payload: budget(16384) }, ctx(undefined, "max")),
	alreadyAdaptive: send({ model: "zcode/GLM-5.4", thinking: { type: "adaptive", display: "summarized" }, output_config: { effort: "max" } }),
	noDisplay: send({ model: "zcode/GLM-5.4", max_tokens: 128000, thinking: { type: "enabled", budget_tokens: 16384 } }),
	chat: send({ model: "auto/glm-5.3", reasoning_effort: "max" }, model({ id: "auto/glm-5.3", api: "openai-completions" }), "max"),
	empty: send(undefined),
};
process.stdout.write(JSON.stringify(out));
