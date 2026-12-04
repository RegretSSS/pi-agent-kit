import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { isDeepStrictEqual } from "node:util";

const DEFAULT_SOURCE = new URL("../extensions/session-trim.ts", import.meta.url).pathname;
const DEFAULT_TODO = new URL("../extensions/todo.ts", import.meta.url).pathname;
const todoModule = (source) => import(pathToFileURL(source ?? DEFAULT_TODO).href);
const trimModule = (source, tag) => import(`${pathToFileURL(source ?? DEFAULT_SOURCE).href}${tag ? `?variant=${tag}` : ""}`);
const [scenario] = process.argv.slice(2);
const spec = JSON.parse(readFileSync(0, "utf8") || "{}");
const digest = (value) => createHash("sha256").update(JSON.stringify(value)).digest("hex").slice(0, 16);
const stamp = () => ({ timestamp: Date.now() });
const usage = () => ({ input: 120, output: 30, cacheRead: 0, cacheWrite: 0, totalTokens: 150, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } });
const live = () => import(pathToFileURL(join(process.env.PI_PACKAGE_ROOT, "dist/core/session-manager.js")).href);
const piUsage = () => import(pathToFileURL(join(process.env.PI_PACKAGE_ROOT, "dist/core/usage-totals.js")).href);

const KINDS = ["name", "record", "thinking", "model", "user", "call", "result", "compaction", "call", "result", "call", "result", "compaction", "call", "result", "call", "result", "compaction", "call", "result", "answer"];
const FIRST_KEPT = { 7: "e5", 12: "e10", 17: "e15" };
const TYPES = { name: "session_info", record: "custom", thinking: "thinking_level_change", model: "model_change", compaction: "compaction", user: "message", call: "message", result: "message", answer: "message" };
const MEGABYTE = 1024 * 1024;

function script(firstKept = FIRST_KEPT) {
	return KINDS.map((kind, index) => ({ id: `e${index}`, parentId: index ? `e${index - 1}` : null, type: TYPES[kind], customType: kind === "record" ? "subagents:record" : undefined, firstKeptEntryId: firstKept[index], kind }));
}

function frost() {
	return [
		{ id: "u1", parentId: null, type: "message", message: { role: "user", content: [{ type: "text", text: "看看" }] } },
		{ id: "c1", parentId: "u1", type: "compaction", firstKeptEntryId: "a1", summary: "摘要一", tokensBefore: 10, details: { kept: ["a1"] } },
		{ id: "a1", parentId: "c1", type: "message", message: { role: "assistant", content: [{ type: "text", text: "第一段回答" }], usage: { input: 5 } } },
		{ id: "x1", parentId: "a1", type: "custom", customType: "note", data: { hello: "world" } },
		{ id: "n1", parentId: "x1", type: "session_info", name: "名字" },
	];
}

const accessorOf = (target, field) => typeof Object.getOwnPropertyDescriptor(target, field)?.get === "function";
const coldParts = (entry) => {
	if (entry.type === "message") return [[entry.message, "content"]];
	if (entry.type === "compaction") return [[entry, "summary"], [entry, "details"]];
	if (entry.type === "custom") return [[entry, "data"]];
	return [];
};
const contentOf = (entry) => {
	if (entry.type === "message") return entry.message.content;
	if (entry.type === "compaction" || entry.type === "branch_summary") return [entry.summary, entry.details];
	if (entry.type === "custom") return entry.data;
	if (entry.type === "custom_message") return [entry.content, entry.details];
	return entry;
};
const heldOf = (entry) => (entry.type === "message" ? entry.message.content : entry.type === "compaction" || entry.type === "branch_summary" ? entry.summary : entry.type === "custom" ? entry.data : entry.type === "custom_message" ? entry.content : entry.type === "context_edit" ? entry.replacement : entry);
const coldNow = (entry) => coldParts(entry).some(([target, field]) => accessorOf(target, field));
const coldCount = (entries) => entries.filter(coldNow).length;
const truthAnchor = (path, keep) => {
	const compactions = path.flatMap((entry, index) => (entry.type === "compaction" ? [index] : []));
	const chosen = compactions[Math.max(0, compactions.length - keep)];
	if (chosen === undefined) return undefined;
	const at = path.findIndex((entry) => entry.id === path[chosen].firstKeptEntryId);
	return at >= 0 ? at : undefined;
};

function frostScene(mod) {
	const state = () => ({ fileEntries: [{ type: "session", id: "head" }, ...frost()], byId: new Map(), flushed: true });
	const first = state();
	const path = first.fileEntries.slice(1);
	const report = mod.applyTrim(first, path, 3);
	const untouched = mod.applyTrim(first, path, 3);
	const kept = first.fileEntries.slice(1);
	const shapes = Object.fromEntries(kept.map((entry) => [entry.id, { cold: coldParts(entry).map(([target, field]) => accessorOf(target, field)), value: JSON.parse(JSON.stringify(entry)) }]));
	const reread = mod.applyTrim(first, path, 3);
	return { report, untouched, reread, order: first.fileEntries.map((entry) => entry.id), shapes };
}

async function wiring(mod, dir) {
	const handlers = {};
	const timers = [];
	const notes = [];
	const lines = ['{"type":"message","id":"big","parentId":null,"timestamp":"2026-11-30T00:00:00.000Z","message":{"role":"user","content":[{"type":"text","text":"' + "长".repeat(70000) + '"}]}}'];
	lines.push(`{"type":"custom","customType":"note","data":${JSON.stringify({ blob: "x".repeat(150000) })},"id":"note","parentId":"big","timestamp":"2026-11-30T00:00:00.000Z"}`);
	for (let n = 0; n < 206; n++) lines.push(`{"type":"message","id":"e${n}","parentId":${n ? `"e${n - 1}"` : '"note"'},"timestamp":"2026-11-30T00:00:00.000Z","message":{"role":"user","content":[{"type":"text","text":"第 ${n} 条"}]}}`);
	lines.push('{"type":"compaction","id":"c0","parentId":"e205","timestamp":"2026-11-30T00:00:01.000Z","firstKeptEntryId":"e203","summary":"摘要","tokensBefore":1}');
	const file = join(dir, "wiring.jsonl");
	writeFileSync(file, `${lines.join("\n")}\n`);
	const path = lines.map((line) => JSON.parse(line));
	const manager = { fileEntries: [{ type: "session", id: "head" }, ...path], byId: new Map(path.map((entry) => [entry.id, entry])), flushed: true, sessionFile: file, getBranch: () => path };
	const set = globalThis.setTimeout;
	const clear = globalThis.clearTimeout;
	globalThis.setTimeout = (fn, delay) => {
		const timer = { fn, delay, cleared: false, done: false };
		timers.push(timer);
		return timer;
	};
	globalThis.clearTimeout = (timer) => {
		if (timer) timer.cleared = true;
	};
	const run = () => {
		for (const timer of timers) {
			if (timer.done || timer.cleared) continue;
			timer.done = true;
			timer.fn();
		}
	};
	const pending = () => timers.filter((timer) => !timer.done).map((timer) => timer.delay);
	const fire = async (name, payload = {}, view = { sessionManager: manager, ui: { notify: (text) => notes.push(text) } }) => {
		const before = timers.length;
		for (const handler of handlers[name] ?? []) await handler({ type: name, ...payload }, view);
		return timers.slice(before).map((timer) => timer.delay);
	};
	try {
		mod.default({ on: (name, handler) => (handlers[name] ??= []).push(handler), getSettings: () => ({ sessionTrim: { minEntries: 0 } }) });
		const steps = [];
		steps.push(["session_start", ...(await fire("session_start"))]);
		run();
		const firstNotes = [...notes];
		const coldAfterStart = coldNow(manager.fileEntries[1]);
		steps.push(["compact-retry", ...(await fire("session_compact", { willRetry: true }))]);
		steps.push(["compact", ...(await fire("session_compact", { willRetry: false }))]);
		run();
		steps.push(["tree", ...(await fire("session_tree"))]);
		run();
		manager.fileEntries.slice(1, 201).forEach((entry) => JSON.stringify(entry));
		const stormText = manager.fileEntries[200].message.content[0].text;
		const longOnes = [manager.fileEntries[1].message.content[0].text.length, manager.fileEntries[2].data.blob.length];
		const pendingAfterStorm = pending();
		run();
		const settledCold = coldNow(manager.fileEntries[1]);
		const notesAfterStorm = notes.length;
		steps.push(["shutdown", ...(await fire("session_shutdown", {}, {}))]);
		steps.push(["start-after-shutdown", ...(await fire("session_start"))]);
		const clearedAfterShutdown = timers.filter((timer) => !timer.done).every((timer) => timer.cleared);
		const gone = { fileEntries: [{ type: "session", id: "head" }, ...frost()], byId: new Map(), flushed: true, sessionFile: join(dir, "missing.jsonl"), getBranch: () => frost() };
		const warns = [];
		mod.default({ on: (name, handler) => (handlers[name] ??= []).push(handler), getSettings: () => ({ sessionTrim: { minEntries: 0 } }) });
		await fire("session_start", {}, { sessionManager: gone, ui: { notify: (text) => warns.push(text) } });
		run();
		const lostValue = [gone.fileEntries[1].message.content, gone.fileEntries[2].summary];
		return { steps, firstNotes, coldAfterStart, stormText, longOnes, pendingAfterStorm, settledCold, notesAfterStorm, clearedAfterShutdown, lostValue, lostWarns: warns.filter((text) => text.includes("读不回来")) };
	} finally {
		globalThis.setTimeout = set;
		globalThis.clearTimeout = clear;
	}
}

async function pure(source) {
	const mod = await trimModule(source);
	const path = script();
	const dir = mkdtempSync(join(tmpdir(), "kit-trim-pure-"));
	try {
		return {
			anchors: [1, 2, 3, 5].map((keep) => mod.anchorOf(path, keep)),
			none: mod.anchorOf(path.filter((entry) => entry.kind !== "compaction"), 1) ?? null,
			orphan: [1, 2, 3].map((keep) => mod.anchorOf(script({}), keep)),
			policies: [undefined, {}, { enabled: false }, { keepCompactions: 0 }, { keepCompactions: 2.5 }, { keepCompactions: 7, minEntries: -1 }, { minEntries: 40 }].map((settings) => mod.policyOf(settings)),
			plans: [{}, { minEntries: 0 }, { keepCompactions: 1, minEntries: 0 }, { keepCompactions: 2, minEntries: 10 }, { keepCompactions: 2, minEntries: 9 }, { keepCompactions: 3, minEntries: 5 }, { keepCompactions: 3, minEntries: 4 }].map((settings) => mod.planOf(path, mod.policyOf(settings))),
			frost: frostScene(mod),
			wiring: await wiring(mod, dir),
		};
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
}

async function build(dir, options) {
	const { SessionManager } = await live();
	mkdirSync(dir, { recursive: true });
	const sm = SessionManager.create(dir, join(dir, "sessions"));
	sm.appendSessionInfo("大工程");
	sm.appendThinkingLevelChange("high");
	sm.appendModelChange("prov", "old-model");
	sm.appendMessage({ role: "user", content: [{ type: "text", text: "开始" }], ...stamp() });
	sm.appendCustomEntry("subagents:record", { id: "agent-early", handle: "scout", sessionId: "s-early" });
	sm.appendCustomEntry("todo-op", { op: "add", id: 1, text: "第一件事" });
	const per = Math.ceil(options.rounds / options.compactions);
	const marks = [];
	let round = 0;
	for (let part = 0; part < options.compactions; part++) {
		for (let n = 0; n < per; n++, round++) {
			const call = `call_${round}`;
			sm.appendMessage({ role: "assistant", content: [{ type: "toolCall", id: call, name: "bash", arguments: { command: `echo ${round}` } }], provider: "prov", model: "m-1", stopReason: "toolUse", usage: usage(), ...stamp() });
			const result = sm.appendMessage({ role: "toolResult", toolCallId: call, toolName: "bash", content: [{ type: "text", text: `${round}:${"x".repeat(options.pad)}` }], isError: false, ...stamp() });
			if (n === per - options.keptBack) marks.push(result);
			if (round % 7 === 0) sm.appendCustomEntry("todo-op", { op: "add", id: round / 7 + 2, text: `第 ${round} 轮的待办` });
		}
		sm.appendCustomEntry("todo-op", { op: "status", id: 1, status: "done" });
		sm.appendCompaction(`第 ${part + 1} 段的摘要`, marks[part], 12345);
	}
	sm.appendModelChange("prov", "new-model");
	sm.appendLabelChange(marks[marks.length - 1], "关键一步");
	sm.appendMessage({ role: "assistant", content: [{ type: "text", text: "收尾" }], provider: "prov", model: "new-model", stopReason: "stop", usage: usage(), ...stamp() });
	return sm;
}

function footerOf(pi, entries) {
	const totals = pi.createUsageTotals();
	let hit;
	for (const entry of entries) {
		if (entry.type === "usage") pi.addUsageToTotals(totals, entry.usage);
		else if (entry.type === "message" && entry.message.role === "assistant") {
			pi.addUsageToTotals(totals, entry.message.usage);
			const prompt = entry.message.usage.input + entry.message.usage.cacheRead + entry.message.usage.cacheWrite;
			hit = prompt > 0 ? (entry.message.usage.cacheRead / prompt) * 100 : undefined;
		} else if (entry.type === "message" && entry.message.role === "toolResult" && entry.message.usage) pi.addUsageToTotals(totals, entry.message.usage);
		else if ((entry.type === "branch_summary" || entry.type === "compaction") && entry.usage) pi.addUsageToTotals(totals, entry.usage);
	}
	return { totals: JSON.parse(JSON.stringify(totals)), hit: hit ?? null, breakdown: pi.getUsageCostBreakdown(entries) };
}

async function facts(sm, pi) {
	const { reconstructTodos } = await todoModule(spec.todo);
	const context = sm.buildSessionContext();
	const branch = sm.getBranch();
	return {
		context: digest(context.messages),
		thinking: context.thinkingLevel,
		model: context.model,
		name: sm.getSessionName(),
		count: sm.getEntryCount(),
		branch: digest(branch.map((entry) => entry.id)),
		lead: branch.slice(0, 6).map((entry) => `${entry.type}${entry.customType ? `:${entry.customType}` : ""}`),
		length: branch.length,
		roots: sm.getTree().length,
		tree: digest(JSON.stringify(sm.getTree(), (key, value) => (key === "entry" ? value.id : value))),
		label: branch.map((entry) => sm.getLabel(entry.id)).filter(Boolean),
		todo: reconstructTodos(branch),
		stats: footerOf(pi, sm.getEntries()),
	};
}

const fileFacts = (file) => ({ bytes: statSync(file).size, head: digest(readFileSync(file).subarray(0, 4096)), lines: readFileSync(file).toString().split("\n").length });

const trim = (mod, sm, ui, settings = { getSettings: () => spec.settings ?? {} }) => mod.trimSession({ getSettings: settings.getSettings }, { sessionManager: sm, ui }, settings.hooks);

async function real(source) {
	const mod = await trimModule(source);
	const { SessionManager } = await live();
	const pi = await piUsage();
	const notes = [];
	const ui = { notify: (text) => notes.push(text) };
	const out = {};
	const sm = await build(spec.dir, spec.build);
	const file = sm.getSessionFile();
	const before = await facts(sm, pi);
	const path = sm.getBranch();
	const anchor = truthAnchor(path, spec.settings.sessionTrim.keepCompactions);
	const warmIds = path.slice(anchor).map((entry) => entry.id);
	const held = new Map(path.map((entry) => [entry.id, heldOf(entry)]));
	const full = new Map(sm.getEntries().map((entry) => [entry.id, JSON.stringify(entry)]));
	const contents = new Map(sm.getEntries().map((entry) => [entry.id, JSON.stringify(contentOf(entry))]));
	const fileBefore = fileFacts(file);
	out.before = before;
	out.window = { anchor, warm: warmIds.length };
	const report = await trim(mod, sm, ui);
	const cold = coldCount(sm.getEntries());
	const warmSame = warmIds.every((id) => Object.is(heldOf(sm.getEntry(id)), held.get(id)));
	const after = await facts(sm, pi);
	const coldOnes = sm.getEntries().filter((entry) => !warmIds.includes(entry.id) && coldParts(entry).length > 0);
	const picks = [coldOnes[0], coldOnes[coldOnes.length >> 1], coldOnes.at(-1)];
	const same = (entry) => isDeepStrictEqual(JSON.parse(JSON.stringify(entry)), JSON.parse(full.get(entry.id)));
	const whyNot = (entry) => {
		const parsed = JSON.parse(full.get(entry.id));
		const left = Object.keys(entry).filter((key) => !isDeepStrictEqual(entry[key], parsed[key]));
		const message = entry.message && parsed.message ? Object.keys(entry.message).filter((key) => !isDeepStrictEqual(entry.message[key], parsed.message[key])) : [];
		return [entry.id, entry.type, entry.message?.role, left, message, Object.keys(entry).length, Object.keys(parsed).length];
	};
	const sameContent = (entry) => isDeepStrictEqual(JSON.parse(JSON.stringify(contentOf(entry))), JSON.parse(contents.get(entry.id)));
	out.trimmed = {
		report,
		after,
		notes: [...notes],
		file: fileFacts(file),
		warmSame,
		cold,
		outside: coldOnes.length,
		sample: picks.map((entry) => [entry.id, same(entry), coldNow(entry)]),
	};
	out.storm = { equal: sm.getEntries().every((entry) => full.has(entry.id) && same(entry)), cold: coldCount(sm.getEntries()), odd: sm.getEntries().filter((entry) => !(full.has(entry.id) && same(entry))).slice(0, 4).map(whyNot) };
	out.retrim = { report: await trim(mod, sm, ui), cold: coldCount(sm.getEntries()), notes: notes.length, stats: digest((await facts(sm, pi)).stats) === digest(before.stats) };
	sm.appendMessage({ role: "user", content: [{ type: "text", text: "裁剪之后" }], ...stamp() });
	const appendedEntry = sm.getEntry(sm.getLeafId());
	full.set(appendedEntry.id, JSON.stringify(appendedEntry));
	contents.set(appendedEntry.id, JSON.stringify(contentOf(appendedEntry)));
	out.appended = { after: await facts(sm, pi), file: fileFacts(file), cold: coldCount(sm.getEntries()) };
	const types = new Map(sm.getEntries().map((entry) => [entry.id, entry.type]));
	const forkedFile = sm.createBranchedSession(sm.getLeafId());
	const forked = SessionManager.open(forkedFile);
	const known = forked.getEntries().filter((entry) => contents.has(entry.id));
	const missing = [...contents.keys()].filter((id) => !forked.getEntry(id));
	out.forked = { ...(await facts(forked, pi)), full: known.length > 0 && known.every(sameContent), missing: missing.map((id) => types.get(id)), count: forked.getEntryCount() };
	const again = SessionManager.open(file);
	const againBefore = fileFacts(file);
	out.reopened = { report: await trim(mod, again, ui), after: await facts(again, pi), file: fileFacts(file), grew: againBefore.lines };
	const small = await build(join(spec.dir, "small"), { rounds: 2, pad: 8, compactions: 1, keptBack: 1 });
	const smallBefore = await facts(small, pi);
	out.untouched = { report: await trim(mod, small, ui), same: digest(await facts(small, pi)) === digest(smallBefore), length: smallBefore.length };
	const memory = SessionManager.inMemory(spec.dir);
	memory.appendThinkingLevelChange("high");
	const say = (n) => memory.appendMessage({ role: "user", content: [{ type: "text", text: `不落盘 ${n}` }], ...stamp() });
	for (let n = 0; n < 14; n++) say(n);
	const kept = memory.getLeafId();
	for (let n = 14; n < 20; n++) say(n);
	memory.appendCompaction("不落盘会话的摘要", kept, 1);
	out.memory = { flushed: memory.flushed, report: await trim(mod, memory, ui), length: memory.getEntryCount() };
	const off = await build(join(spec.dir, "off"), spec.build);
	const offFacts = await facts(off, pi);
	const offBefore = digest(offFacts);
	const offReport = await trim(mod, off, ui, { getSettings: () => ({ sessionTrim: { enabled: false } }) });
	const offAfter = await facts(off, pi);
	out.disabled = { report: offReport, same: digest(offAfter) === offBefore, diff: Object.keys(offAfter).filter((key) => digest(offAfter[key]) !== digest(offFacts[key])) };
	const gone = await build(join(spec.dir, "gone"), spec.build);
	gone.sessionFile = join(spec.dir, "gone", "missing.jsonl");
	const warns = [];
	const hooks = { rearm: () => {}, warn: (text) => warns.push(text) };
	const lostReport = await trim(mod, gone, ui, { getSettings: () => spec.settings ?? {}, hooks });
	const colds = gone.getEntries().filter((entry) => !warmIds.includes(entry.id) && entry.type === "message");
	out.lost = { fresh: lostReport?.fresh > 0, values: [colds[0].message.content, colds[1].message.content], warns };
	out.fileBefore = fileBefore;
	return out;
}

async function edge(source) {
	const mod = await trimModule(source);
	const { SessionManager } = await live();
	const notes = [];
	const hooks = { rearm: () => {}, warn: (text) => notes.push(text) };
	const dir = join(spec.dir, "edge");
	mkdirSync(dir, { recursive: true });
	const sm = SessionManager.create(dir, join(dir, "sessions"));
	const file = sm.getSessionFile();
	const say = (text) => sm.appendMessage({ role: "user", content: [{ type: "text", text }], ...stamp() });
	const size = () => statSync(file).size;
	say("x");
	const one = size();
	say("xx");
	const fixed = size() - one - 2;
	const at = MEGABYTE - 300;
	say("x".repeat(at - size() - fixed));
	const start = size();
	const target = say("x".repeat(2000 - fixed));
	const line = size() - start;
	for (; size() < 2 * MEGABYTE + 65536; ) say("y".repeat(60000));
	const bytes = readFileSync(file);
	const from = bytes.lastIndexOf(10, MEGABYTE - 1) + 1;
	const until = bytes.indexOf(10, MEGABYTE);
	const straddles = from === start && until === start + line - 1 && JSON.parse(bytes.subarray(from, until).toString("utf8")).id === target;
	sm.appendCompaction("只留最后一条", sm.getLeafId(), 1);
	const settings = { getSettings: () => ({ sessionTrim: { keepCompactions: 1, minEntries: 10 } }), hooks };
	const path = sm.getBranch();
	const anchor = mod.planOf(path, mod.policyOf(settings.getSettings().sessionTrim));
	const warm = new Set(path.slice(anchor ?? path.length).map((entry) => entry.id));
	const full = new Map(sm.getEntries().map((entry) => [entry.id, JSON.parse(JSON.stringify(entry))]));
	const report = await trim(mod, sm, { notify: () => {} }, settings);
	const outside = sm.getEntries().filter((entry) => !warm.has(entry.id));
	const cold = outside.filter(coldNow).length;
	const whole = new Map(outside.map((entry) => [entry.id, isDeepStrictEqual(JSON.parse(JSON.stringify(entry)), full.get(entry.id))]));
	return {
		ready: { straddles, line, fullBlock: bytes.length - MEGABYTE >= MEGABYTE },
		report,
		outside: outside.length,
		cold,
		whole: whole.get(target),
		others: [...whole].filter(([id, same]) => id !== target && !same).length,
		warns: notes.filter((text) => text.includes("读不回来")).length,
	};
}

async function late(source) {
	const mod = await trimModule(source);
	const { SessionManager } = await live();
	const notes = [];
	const settings = { getSettings: () => ({ sessionTrim: { keepCompactions: 1, minEntries: 10 } }), hooks: { rearm: () => {}, warn: (text) => notes.push(text) } };
	const dir = join(spec.dir, "late");
	mkdirSync(dir, { recursive: true });
	const sm = SessionManager.create(dir, join(dir, "sessions"));
	const say = (text) => sm.appendMessage({ role: "user", content: [{ type: "text", text }], ...stamp() });
	const held = (id) => JSON.parse(JSON.stringify(sm.getEntry(id).message.content));
	for (let n = 0; n < 14; n++) say(`早 ${n}`);
	const earlyId = sm.getLeafId();
	const earlyWhole = held(earlyId);
	say("第一次压缩从这里保留");
	sm.appendCompaction("第一段", sm.getLeafId(), 1);
	say("第一次的窗口里");
	const first = await trim(mod, sm, { notify: () => {} }, settings);
	const earlyCold = coldNow(sm.getEntry(earlyId));
	const earlyBack = isDeepStrictEqual(held(earlyId), earlyWhole);
	const targetId = say("偏移表建好之后才追加");
	const targetWhole = held(targetId);
	say("第二次压缩从这里保留");
	sm.appendCompaction("第二段", sm.getLeafId(), 1);
	say("第二次的窗口里");
	const second = await trim(mod, sm, { notify: () => {} }, settings);
	const cold = coldNow(sm.getEntry(targetId));
	const whole = isDeepStrictEqual(held(targetId), targetWhole);
	const stillWhole = isDeepStrictEqual(held(earlyId), earlyWhole);
	return { first, earlyCold, earlyBack, second, cold, whole, stillWhole, warns: notes.filter((text) => text.includes("读不回来")).length };
}

async function fixture() {
	const { SessionManager } = await live();
	mkdirSync(spec.cwd, { recursive: true });
	const sm = SessionManager.create(spec.cwd, spec.sessionDir);
	sm.appendSessionInfo("压力会话");
	sm.appendThinkingLevelChange("high");
	sm.appendModelChange(spec.provider, spec.model);
	sm.appendMessage({ role: "user", content: [{ type: "text", text: "开始" }], ...stamp() });
	sm.appendCustomEntry("todo-op", { op: "add", id: 1, text: "裁剪窗口之前加的待办" });
	const marks = [];
	let last;
	let round = 0;
	for (let part = 0; part < spec.compactions; part++) {
		for (let n = 0; n < spec.per; n++, round++) {
			const call = `call_${round}`;
			sm.appendMessage({ role: "assistant", content: [{ type: "toolCall", id: call, name: "bash", arguments: { command: `echo ${round}` } }], provider: spec.provider, model: spec.model, stopReason: "toolUse", usage: usage(), ...stamp() });
			const result = sm.appendMessage({ role: "toolResult", toolCallId: call, toolName: "bash", content: [{ type: "text", text: `${round}:${"x".repeat(spec.pad)}` }], isError: false, ...stamp() });
			if (n === spec.per - 3) marks.push(result);
		}
		last = sm.appendCompaction(`第 ${part + 1} 段的摘要`, marks[part], 12345);
	}
	sm.appendCompaction("收尾摘要:上一轮做完了", last, 1);
	sm.appendCustomEntry("todo-op", { op: "status", id: 1, status: "in_progress" });
	sm.appendMessage({ role: "assistant", content: [{ type: "text", text: "上一轮的收尾" }], provider: spec.provider, model: spec.model, stopReason: "stop", usage: usage(), ...stamp() });
	return { file: sm.getSessionFile(), entries: sm.getEntryCount(), bytes: statSync(sm.getSessionFile()).size };
}

let out = {};
if (scenario === "pure") out.pure = await pure(spec.source);
else if (scenario === "real") out.real = await real(spec.source);
else if (scenario === "fixture") out.fixture = await fixture();
else if (scenario === "edge") out.edge = await edge(spec.source);
else if (scenario === "late") out.late = await late(spec.source);
process.stdout.write(JSON.stringify(out));
