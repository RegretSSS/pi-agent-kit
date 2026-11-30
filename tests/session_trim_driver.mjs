import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const DEFAULT_SOURCE = new URL("../extensions/session-trim.ts", import.meta.url).pathname;
const DEFAULT_TODO = new URL("../extensions/todo.ts", import.meta.url).pathname;
const TRIM_HOOK = Symbol.for("pi-agent-kit.session-trim");
const todoModule = (source) => import(pathToFileURL(source ?? DEFAULT_TODO).href);
const trimModule = (source, tag) => import(`${pathToFileURL(source ?? DEFAULT_SOURCE).href}${tag ? `?variant=${tag}` : ""}`);
const [scenario] = process.argv.slice(2);
const spec = scenario === "pure" ? {} : JSON.parse(readFileSync(0, "utf8"));
const digest = (value) => createHash("sha256").update(JSON.stringify(value)).digest("hex").slice(0, 16);
const stamp = () => ({ timestamp: Date.now() });
const usage = () => ({ input: 120, output: 30, cacheRead: 0, cacheWrite: 0, totalTokens: 150, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } });
const live = () => import(pathToFileURL(join(process.env.PI_PACKAGE_ROOT, "dist/core/session-manager.js")).href);

const KINDS = ["name", "record", "thinking", "model", "user", "call", "result", "compaction", "call", "result", "call", "result", "compaction", "call", "result", "call", "result", "compaction", "call", "result", "answer"];
const FIRST_KEPT = { 7: "e5", 12: "e10", 17: "e15" };
const TYPES = { name: "session_info", record: "custom", thinking: "thinking_level_change", model: "model_change", compaction: "compaction", user: "message", call: "message", result: "message", answer: "message" };

function script(firstKept = FIRST_KEPT) {
	return KINDS.map((kind, index) => ({ id: `e${index}`, parentId: index ? `e${index - 1}` : null, type: TYPES[kind], customType: kind === "record" ? "subagents:record" : undefined, firstKeptEntryId: firstKept[index], kind }));
}

function fake(entries) {
	return { fileEntries: [{ type: "session", id: "head" }, ...entries], byId: new Map(entries.map((entry) => [entry.id, entry])), flushed: true };
}

async function pure(source) {
	const mod = await trimModule(source);
	const path = script();
	const apply = (keep) => {
		const state = fake(script());
		const anchor = mod.anchorOf(state.fileEntries, keep);
		const report = mod.applyTrim(state, state.fileEntries, anchor);
		return { anchor, report, chain: state.fileEntries.map((entry) => entry.kind ?? "head"), links: state.fileEntries.slice(1).map((entry) => entry.parentId), size: state.byId.size };
	};
	return {
		anchors: [1, 2, 3, 5].map((keep) => mod.anchorOf(path, keep)),
		none: mod.anchorOf(path.filter((entry) => entry.kind !== "compaction"), 1) ?? null,
		orphan: [1, 2, 3].map((keep) => mod.anchorOf(script({}), keep)),
		leads: [0, 5, 10, 21].map((anchor) => mod.leadOf(path, anchor).map((entry) => entry.kind)),
		policies: [undefined, {}, { enabled: false }, { keepCompactions: 0 }, { keepCompactions: 2.5 }, { keepCompactions: 7, minEntries: -1 }, { minEntries: 40 }].map((settings) => mod.policyOf(settings)),
		plans: [{}, { minEntries: 0 }, { keepCompactions: 1, minEntries: 0 }, { keepCompactions: 2, minEntries: 10 }, { keepCompactions: 2, minEntries: 6 }].map((settings) => mod.planOf(path, mod.policyOf(settings))),
		applied: apply(2),
		tight: apply(1),
	};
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

async function facts(sm) {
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
		label: branch.map((entry) => sm.getLabel(entry.id)).filter(Boolean),
		todo: reconstructTodos(branch),
	};
}

const fileFacts = (file) => ({ bytes: statSync(file).size, head: digest(readFileSync(file).subarray(0, 4096)), lines: readFileSync(file).toString().split("\n").length });

const trim = (mod, sm, ui, settings = { getSettings: () => spec.settings ?? {} }) => mod.trimSession({ getSettings: settings.getSettings, appendEntry: (type, data) => sm.appendCustomEntry(type, data) }, { sessionManager: sm, ui });

async function real(source) {
	const mod = await trimModule(source);
	const { SessionManager } = await live();
	const { todoCheckpoint } = await todoModule(spec.todo);
	const notes = [];
	const calls = [];
	const ui = { notify: (text) => notes.push(text) };
	const pi = { getSettings: () => spec.settings ?? {} };
	const out = {};
	const sm = await build(spec.dir, spec.build);
	const file = sm.getSessionFile();
	out.before = await facts(sm);
	const fileBefore = fileFacts(file);
	let snapshots = 0;
	mod.beforeSessionTrim("todo", (append, path, window) => {
		todoCheckpoint((type, data) => {
			append(type, data);
			snapshots++;
		})(path, window);
	});
	await (await trimModule(undefined, "again")).beforeSessionTrim("spy", (append, path, window) => calls.push([path.length, window.length]));
	out.trimmed = { report: await trim(mod, sm, ui), after: await facts(sm), snapshots, calls, notes: [...notes], file: fileFacts(file) };
	sm.appendMessage({ role: "user", content: [{ type: "text", text: "裁剪之后" }], ...stamp() });
	out.appended = { after: await facts(sm), file: fileFacts(file) };
	out.forked = await facts(SessionManager.open(sm.createBranchedSession(sm.getLeafId())));
	const again = SessionManager.open(file);
	out.reopened = { report: await trim(mod, again, ui), after: await facts(again), snapshots, notes: [...notes] };
	out.fileBefore = fileBefore;
	const small = await build(join(spec.dir, "small"), { rounds: 4, pad: 8, compactions: 1, keptBack: 1 });
	const smallBefore = await facts(small);
	out.untouched = { report: await trim(mod, small, ui), same: digest(await facts(small)) === digest(smallBefore), length: smallBefore.length };
	const memory = SessionManager.inMemory(spec.dir);
	memory.appendThinkingLevelChange("high");
	const say = (n) => memory.appendMessage({ role: "user", content: [{ type: "text", text: `不落盘 ${n}` }], ...stamp() });
	for (let n = 0; n < 14; n++) say(n);
	const kept = memory.getLeafId();
	for (let n = 14; n < 20; n++) say(n);
	memory.appendCompaction("不落盘会话的摘要", kept, 1);
	out.memory = { flushed: memory.flushed, report: await trim(mod, memory, ui), length: memory.getEntryCount() };
	const off = await build(join(spec.dir, "off"), spec.build);
	const offBefore = digest(await facts(off));
	out.disabled = { report: await trim(mod, off, ui, { getSettings: () => ({ sessionTrim: { enabled: false } }) }), same: digest(await facts(off)) === offBefore };
	out.replaced = await replaced(mod, pi);
	out.unloaded = await unloaded(mod, pi);
	const failing = await build(join(spec.dir, "failing"), spec.build);
	const failingBefore = digest(await facts(failing));
	const failingNotes = [];
	mod.beforeSessionTrim("failing", () => {
		throw new Error("checkpoint failed");
	});
	out.failing = { report: await trim(mod, failing, { notify: (text) => failingNotes.push(text) }), same: digest(await facts(failing)) === failingBefore, notes: failingNotes };
	return out;
}

function mount() {
	const handlers = {};
	const state = { calls: 0, expired: false };
	const pi = {
		on: (event, handler) => {
			(handlers[event] ??= []).push(handler);
		},
		registerTool: () => {},
		registerCommand: () => {},
		appendEntry: () => {
			state.calls++;
			if (state.expired) throw new Error("This extension ctx is stale after session replacement or reload.");
		},
	};
	return {
		pi,
		state,
		expire: () => {
			state.expired = true;
		},
		fire: async (event, ctx) => {
			for (const handler of handlers[event] ?? []) await handler({ type: event }, ctx);
		},
	};
}

async function todoFactory(tag) {
	const ext = join(spec.dir, "ext");
	const modules = join(ext, "node_modules");
	mkdirSync(modules, { recursive: true });
	const links = [[join(process.env.PI_PACKAGE_ROOT, "node_modules", "typebox"), join(modules, "typebox")], [join(process.env.PI_PACKAGE_ROOT, "node_modules", "@earendil-works"), join(modules, "@earendil-works")]];
	for (const [target, link] of links) if (!existsSync(link)) symlinkSync(target, link, "dir");
	const file = join(ext, "todo.ts");
	if (!existsSync(file)) writeFileSync(file, readFileSync(spec.todo ?? DEFAULT_TODO));
	return (await import(`${pathToFileURL(file).href}?variant=${tag}`)).default;
}

const snapshotsOf = (sm) => sm.getBranch().filter((entry) => entry.type === "custom" && entry.customType === "todo-state").length;

async function retired(mod, pi, dir, next) {
	const session = await build(join(spec.dir, dir), spec.build);
	const ui = { notify: () => {} };
	const first = mount();
	delete globalThis[TRIM_HOOK];
	await (await todoFactory("first"))(first.pi);
	await first.fire("session_start", { sessionManager: session, ui });
	await first.fire("session_shutdown", ui);
	first.expire();
	const second = mount();
	if (next) {
		await (await todoFactory("second"))(second.pi);
		await second.fire("session_start", { sessionManager: session, ui });
	}
	const before = await facts(session);
	const report = await trim(mod, session, ui);
	return { report, snapshots: snapshotsOf(session), stale: first.state.calls, fresh: second.state.calls, kept: report?.kept, length: before.length };
}

const replaced = (mod, pi) => retired(mod, pi, "replaced", true);
const unloaded = (mod, pi) => retired(mod, pi, "unloaded", false);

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
if (scenario === "pure") out.pure = await pure();
else if (scenario === "real") out.real = await real(spec.source);
else if (scenario === "fixture") out.fixture = await fixture();
process.stdout.write(JSON.stringify(out));
