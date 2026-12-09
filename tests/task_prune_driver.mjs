import { readFileSync } from "node:fs";
import { register } from "node:module";
register(new URL("./typebox_shim.mjs", import.meta.url));
const prune = await import("../extensions/task-prune.ts");

const [scenario, payloadRaw] = process.argv.slice(2);
const payload = payloadRaw === "-" ? JSON.parse(readFileSync(0, "utf8")) : payloadRaw ? JSON.parse(payloadRaw) : {};
const PRESENCE = Symbol.for("pi-agent-kit.task-prune.present");
const out = {};
let counter = 0;

function body(spec) {
	if (typeof spec === "string") return spec;
	if (spec && typeof spec.fill === "number") return "x".repeat(spec.fill);
	if (spec && typeof spec.wide === "number") return "中".repeat(spec.wide);
	return "";
}

function build(branch, step) {
	if (step.user) {
		branch.push({ id: step.id ?? `e${++counter}`, type: "message", message: { role: "user", content: body(step.user) } });
		return;
	}
	if (step.compaction) {
		const visible = branch.findLast((entry) => entry.type === "message" && ["user", "assistant"].includes(entry.message?.role));
		branch.push({ id: step.id ?? `e${++counter}`, type: "compaction", summary: "摘要", firstKeptEntryId: step.firstKept ?? visible?.id });
		return;
	}
	if (step.raw) {
		branch.push({ id: step.id ?? `e${++counter}`, ...step.raw });
		return;
	}
	const specs = step.calls ?? [];
	const calls = specs.map((call) => ({ type: "toolCall", id: call.id ?? `c${++counter}`, name: call.name, arguments: call.args ?? {} }));
	branch.push({
		id: step.id ?? `e${++counter}`,
		type: "message",
		message: { role: "assistant", content: [...(step.text ? [{ type: "text", text: body(step.text) }] : []), ...(step.thinking ? [{ type: "thinking", thinking: body(step.thinking) }] : []), ...calls] },
	});
	for (const [at, call] of specs.entries()) {
		for (const op of call.ops ?? []) branch.push({ id: op.$id ?? `e${++counter}`, type: "custom", customType: "todo-op", data: op });
		if (call.missing) continue;
		branch.push({ id: call.$id ?? `e${++counter}`, type: "message", message: { role: "toolResult", toolCallId: calls[at].id, toolName: call.name, content: [{ type: "text", text: body(call.result ?? "") }] } });
	}
}

function branchOf(steps) {
	const branch = [];
	for (const step of steps ?? []) build(branch, step);
	return branch;
}

function view(branch) {
	const edits = new Map();
	for (const entry of branch) if (entry.type === "context_edit") edits.set(entry.targetId, entry.replacement);
	const visible = branch.filter((entry) => entry.type === "message" || entry.type === "custom_message").flatMap((entry) => {
		const edit = edits.get(entry.id);
		if (edit === null) return [];
		if (entry.type === "custom_message") return [{ id: entry.id, role: "custom_message", customType: entry.customType, text: String(entry.content).slice(0, 4000) }];
		const message = entry.message;
		if (message.role === "assistant") {
			const content = edit === undefined ? message.content : edit.content;
			return [{ id: entry.id, role: "assistant", calls: content.filter((item) => item.type === "toolCall").map((item) => item.id), text: content.filter((item) => item.type === "text").map((item) => item.text).join("").slice(0, 40) }];
		}
		if (message.role === "toolResult") {
			const content = edit === undefined ? message.content : edit.content;
			return [{ id: entry.id, role: "toolResult", call: message.toolCallId, len: content[0].text.length, placeholder: edit !== undefined }];
		}
		return [{ id: entry.id, role: "user", text: String(message.content).slice(0, 40) }];
	});
	const calls = new Set(visible.flatMap((item) => item.calls ?? []));
	return { visible, orphans: visible.filter((item) => item.role === "toolResult" && !calls.has(item.call)).length };
}

function brief(record) {
	if (!record) return null;
	return {
		tasks: record.tasks.map((task) => ({ id: task.id, type: task.type, completion: task.completion, startId: task.startId, endId: task.endId, anchorCallId: task.anchorCallId, changes: task.changes })),
		omitted: record.omitted,
		replaced: record.replaced,
		disclosed: record.disclosed,
		netTokens: record.netTokens,
		chains: record.chains,
		trigger: record.trigger,
	};
}

function foldSummary(ledger, branch) {
	return {
		candidates: ledger.candidates.map((item) => ({ key: item.key, id: item.id, anchorCallId: item.anchorCallId, doneCallId: item.doneCallId })),
		tasks: [...ledger.tasks.values()].map((task) => ({ id: task.id, status: task.status, open: task.open, type: task.type })),
		committed: ledger.committed.length,
		retentionIds: ledger.retentionIds,
		omitted: [...ledger.omitted],
		horizon: ledger.horizon,
		horizonId: branch[ledger.horizon]?.id ?? null,
	};
}

function runEvaluation(branch, payload) {
	const ledger = prune.foldLedger(prune.emptyLedger(), branch, 0);
	const policy = prune.policyOf(payload.settings, payload.window);
	const trigger = payload.trigger ?? "in_progress";
	const evaluation = prune.evaluate(branch, ledger, policy, trigger, payload.water ?? null);
	const previous = ledger.retentionIds[ledger.retentionIds.length - 1];
	const rolled = evaluation.record && previous && !ledger.omitted.has(previous) ? previous : undefined;
	const last = { kind: "evaluation", trigger, waterTokens: payload.water ?? null, minNetTokens: policy.minNetTokens, verdicts: evaluation.verdicts };
	return { branch, ledger, policy, evaluation, drafts: prune.draftsFor(evaluation.record, last, rolled, evaluation.text) };
}

if (scenario === "estimate") {
	out.tokens = prune.estimateTokens(payload.text ?? "");
} else if (scenario === "policy") {
	out.policy = { ...prune.policyOf(payload.settings, payload.window), productive: [...prune.policyOf(payload.settings, payload.window).productive] };
} else if (scenario === "retention") {
	out.text = prune.retentionText(payload.tasks ?? [], payload.disclosed ?? [], payload.keep ?? 10);
} else if (scenario === "fold") {
	const branch = branchOf(payload.steps);
	out.ledger = foldSummary(prune.foldLedger(prune.emptyLedger(), branch, 0), branch);
} else if (scenario === "evaluate") {
	const { branch, ledger, policy, evaluation, drafts } = runEvaluation(branchOf(payload.steps), payload);
	out.verdicts = evaluation.verdicts;
	out.record = brief(evaluation.record);
	out.text = evaluation.text;
	out.drafts = drafts.map((draft) => (draft.type === "context_edit" ? `${draft.targetId}:${draft.replacement === null ? "null" : "placeholder"}` : draft.type));
	out.ledger = foldSummary(ledger, branch);
	out.minNetTokens = policy.minNetTokens;
} else if (scenario === "pairing") {
	const branch = branchOf(payload.steps);
	const index = prune.indexBranch(branch);
	const ledger = prune.foldLedger(prune.emptyLedger(), branch, 0);
	out.ok = prune.pairingOk(branch, index, ledger, payload.omit ?? [], payload.replace ?? []);
} else if (scenario === "cold") {
	const branch = branchOf(payload.steps);
	const cut = branch.findIndex((entry) => entry.type === "compaction");
	const kept = branch.findLastIndex((entry, at) => at < cut && entry.id === branch[cut]?.firstKeptEntryId);
	const reads = { hits: 0, tailReads: 0 };
	for (const [at, entry] of branch.slice(0, cut).entries()) {
		if (entry.type !== "message" || !entry.message) continue;
		const content = entry.message.content;
		const mine = at >= kept ? "tailReads" : "hits";
		Object.defineProperty(entry.message, "content", { get() {
			reads[mine] += 1;
			return content;
		}, enumerable: true, configurable: true });
	}
	const ledger = prune.foldLedger(prune.emptyLedger(), branch, 0);
	const evaluation = prune.evaluate(branch, ledger, prune.policyOf(payload.settings, payload.window), "in_progress", null);
	out.hits = reads.hits;
	out.tailReads = reads.tailReads;
	out.verdicts = evaluation.verdicts;
	out.record = brief(evaluation.record);
	out.horizonId = branch[ledger.horizon]?.id ?? null;
} else if (scenario === "session") {
	const handlers = {};
	const commands = {};
	let water = payload.water ?? null;
	const pi = {
		on: (event, handler) => {
			handlers[event] = handler;
		},
		registerCommand: (name, definition) => {
			commands[name] = definition;
		},
		getSettings: () => ({ taskPrune: payload.settings }),
	};
	await prune.default(pi);
	out.presentAfterLoad = globalThis[PRESENCE]?.size ?? 0;
	const branch = [];
	const ctx = {
		sessionManager: { getBranch: () => branch },
		getContextUsage: () => ({ tokens: water, contextWindow: payload.window ?? 1000000, percent: null }),
	};
	await handlers.session_start({}, ctx);
	out.turns = [];
	for (const step of payload.steps ?? []) {
		build(branch, step);
		if (step.water !== undefined) water = step.water;
		const result = await handlers.turn_end({ entries: [] }, ctx);
		const drafts = result?.entries ?? [];
		for (const draft of drafts) {
			if (draft.type === "context_edit") branch.push({ id: `e${++counter}`, type: "context_edit", targetId: draft.targetId, replacement: draft.replacement });
			else if (draft.type === "custom") branch.push({ id: `e${++counter}`, type: "custom", customType: draft.customType, data: draft.data });
			else branch.push({ id: `e${++counter}`, type: "custom_message", customType: draft.customType, content: draft.content, display: draft.display, details: draft.details });
		}
		out.turns.push({ drafts: drafts.map((draft) => (draft.type === "context_edit" ? `${draft.targetId}:${draft.replacement === null ? "null" : "placeholder"}` : draft.type)), verdicts: drafts.find((draft) => draft.type === "custom")?.data?.verdicts ?? null });
	}
	const projected = view(branch);
	out.view = projected.visible;
	out.orphans = projected.orphans;
	out.editCount = branch.filter((entry) => entry.type === "context_edit").length;
	const notes = [];
	await commands.prune.handler([], { ...ctx, ui: { notify: (text) => notes.push(text) } });
	out.report = notes[0];
	if (payload.todoProbe) {
		const todo = await import("../extensions/todo.ts");
		let tool;
		const entries = [];
		await todo.default({ on: () => {}, registerTool: (candidate) => { tool = candidate; }, registerCommand: () => {}, appendEntry: (_type, data) => entries.push(data), getSettings: () => ({}) });
		const todoCtx = { sessionManager: { getBranch: () => [] } };
		await tool.execute("t1", { action: "add", text: "probe" }, undefined, undefined, todoCtx);
		await tool.execute("t2", { action: "status", id: 1, status: "in_progress" }, undefined, undefined, todoCtx);
		const done = () => tool.execute("t3", { action: "status", id: 1, status: "done" }, undefined, undefined, todoCtx);
		out.todoDoneWhilePresent = (await done()).content[0].text;
		await handlers.session_shutdown({}, ctx);
		out.presentAfterShutdown = globalThis[PRESENCE]?.size ?? 0;
		out.todoDoneAfterShutdown = (await done()).content[0].text;
	}
} else {
	throw new Error(`unknown scenario: ${scenario}`);
}

console.log(JSON.stringify(out));
