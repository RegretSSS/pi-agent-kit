import { register } from "node:module";
import { pathToFileURL } from "node:url";
register("./pi_packages_hook.mjs", import.meta.url);
import { readFileSync } from "node:fs";
import { join } from "node:path";
const DEFAULT_SOURCE = new URL("../extensions/quiet-tui.ts", import.meta.url).pathname;
const loadQuiet = (source, tag) => import(`${pathToFileURL(source ?? DEFAULT_SOURCE).href}${tag ? `?variant=${tag}` : ""}`);

const [scenario] = process.argv.slice(2);
const spec = scenario === "pure" ? {} : JSON.parse(readFileSync(0, "utf8"));
const COLOR_CODES = /\x1b\[[0-9;]*m/g;
const unstyled = (line) => line.replace(COLOR_CODES, "");
const htmlText = (html) => (html ?? "").replace(/<[^>]+>/g, "").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&").replace(/&quot;/g, '"').trim();
const cwd = process.cwd();
const OUTPUT = Array.from({ length: 30 }, (_, index) => `line of output text number ${index + 1}`).join("\n");
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const loadPiModule = (relative) => import(pathToFileURL(join(process.env.PI_PACKAGE_ROOT, relative)).href);

async function loadPi() {
	const root = process.env.PI_PACKAGE_ROOT;
	if (!root) throw new Error("PI_PACKAGE_ROOT 未设置");
	const load = loadPiModule;
	const kit = {
		pi: await load("dist/index.js"),
		piTui: await load("node_modules/@earendil-works/pi-tui/dist/index.js"),
		nativeRenderers: await load("dist/core/tools/renderers/index.js"),
		mcpTools: await load("dist/extensions/mcp/tools.js"),
		exportTool: await load("dist/core/export-html/tool-renderer.js"),
		codemodeRendererModule: await load("dist/extensions/codemode/renderer.js"),
	};
	kit.theme = (await load("dist/modes/interactive/theme/theme.js")).theme;
	kit.pi.initTheme("dark", false);
	return kit;
}

async function captureResolver() {
	const quiet = await loadQuiet();
	let resolver;
	await quiet.default({ registerToolRenderer: (candidate) => (resolver = candidate) });
	return resolver;
}

function definition(kit, kind, toolName) {
	if (kind === "unregistered") return undefined;
	if (kind === "plain") return { name: toolName };
	if (kind === "custom") {
		return {
			name: toolName,
			renderCall: () => new kit.piTui.Text("custom call row", 0, 0),
			renderResult: () => new kit.piTui.Text("custom result row", 0, 0),
		};
	}
	if (kind === "mcp") return { name: toolName, ...kit.mcpTools.createMcpToolRenderers("docs/search") };
	if (kind === "codemode") {
		const { renderCall, renderResult } = kit.codemodeRendererModule.codemodeRenderers;
		if (typeof renderCall !== "function" || typeof renderResult !== "function") throw new Error("pi 的 codemode 渲染器不再挂在工具定义上");
		return { name: toolName, renderCall, renderResult };
	}
	return kit.nativeRenderers.withBuiltInRenderers(toolName, undefined);
}

const PLAIN_THEME = { fg: (_color, text) => text, bold: (text) => text };
const textResult = (text, isError = false, details) => ({ content: [{ type: "text", text }], isError, durationMs: 1234, ...(details === undefined ? {} : { details }) });

function snapshot(component) {
	const lines = component.render(100);
	return { rows: lines.length, text: lines.map(unstyled) };
}

function play(kit, scene, resolver) {
	const native = definition(kit, scene.def, scene.toolName);
	const resolved = resolver(scene.toolName, () => native);
	const component = new kit.pi.ToolExecutionComponent(scene.toolName, `call_${scene.name}`, scene.args, { outputPad: 1 }, resolved, { requestRender() {} }, cwd);
	if (scene.expanded) component.setExpanded(true);
	const before = snapshot(component);
	component.markExecutionStarted();
	component.setArgsComplete();
	let running;
	if (scene.partial !== undefined) {
		component.updateResult(textResult(scene.partial, false, scene.partialDetails), true);
		running = snapshot(component);
	}
	component.updateResult(textResult(scene.result.text, scene.result.isError, scene.result.details), false);
	return { passthrough: resolved === native, before, running, final: snapshot(component) };
}

function exportPage(kit, scene, resolver) {
	const renderer = kit.exportTool.createToolHtmlRenderer({
		getToolRenderers: (toolName) => resolver(toolName, () => definition(kit, scene.def, toolName)),
		theme: kit.theme,
		cwd,
		width: 100,
	});
	const callId = `call_${scene.name}`;
	const result = renderer.renderResult(callId, scene.toolName, [{ type: "text", text: scene.result.text }], scene.result.details, scene.result.isError);
	return {
		call: htmlText(renderer.renderCall(callId, scene.toolName, scene.args)),
		collapsed: htmlText(result?.collapsed),
		expanded: htmlText(result?.expanded),
		fallback: result === undefined,
	};
}

const failureText = (error, calls = "read (ok)") => `Script failed\nWall time 3.2 seconds\nOutput:\nScript error:\n${error}\n\nTool calls made before the failure (they are not undone): ${calls}`;
const failure = (content) => ({ content: [{ type: "text", text: content }] });

async function pure(source) {
	const quiet = await loadQuiet(source, "pure");
	return {
		sanitize: [quiet.sanitizeInline("a\x1b]0;pwn\x07b\nc\r\td\x1b[31me\x1b[0mf\x00g"), quiet.sanitizeInline("  x   y ")],
		compact: [quiet.compactArgs({ cmd: "sleep 4; echo X", name: "bg-e2e" }), quiet.compactArgs({ nested: { a: 1 }, list: [1, 2], skip: undefined, nil: null, long: "x".repeat(80) }), quiet.compactArgs("scalar"), quiet.compactArgs([1, "a b"])],
		duration: [0, 1_230, 59_949, 59_999, 60_000, 90_000, 3_599_600, 3_600_000, 7_199_400, 7_260_000].map(quiet.formatDuration),
		takesOver: [
			["bash", { renderCall() {}, renderResult() {} }],
			["codemode", { renderCall() {}, renderResult() {} }],
			["mcp__x__y", { renderCall() {} }],
			["task_create", undefined],
			["task_create", { name: "task_create" }],
			["Agent", { renderCall() {}, renderResult() {} }],
			["custom", { renderCall() {} }],
			["custom", { renderResult() {} }],
		].map(([toolName, base]) => [toolName, quiet.takesOver(toolName, base)]),
		builtins: [...quiet.BUILTIN_TOOLS],
		script: [
			quiet.scriptLines('// @options: {"timeout_ms": 60000}\nconst a = 1;\n\n  const b = 2;  \n'),
			quiet.scriptLines("// @options: x\n// @options: y\nbody"),
			quiet.scriptLines("// @options: only"),
			quiet.scriptLines("{ not code"),
			quiet.scriptLines(undefined),
		],
		progress: [
			quiet.nestedCallProgress([], PLAIN_THEME),
			quiet.nestedCallProgress([{ name: "read", status: "running" }], PLAIN_THEME),
			quiet.nestedCallProgress([{ name: "read", status: "ok", durationMs: 12 }, { name: "grep", args: "{}", status: "error", durationMs: 1200 }], PLAIN_THEME),
			quiet.nestedCallProgress([{ name: "write", status: "cancelled", durationMs: 0 }], PLAIN_THEME),
			quiet.nestedCallProgress([{ name: "x", status: "weird" }, { status: "constructor" }], PLAIN_THEME),
			quiet.nestedCallProgress([{ name: "models.classify", status: "ok", durationMs: 65_000 }], PLAIN_THEME),
		],
		failure: [
			quiet.codemodeFailure(failure(failureText("TypeError: rows is not iterable\n    at <anonymous>"))),
			quiet.codemodeFailure(failure("Invalid options: unknown key \"foo\"")),
			quiet.codemodeFailure(failure("Script failed\nWall time 3.2 seconds\nOutput:\n")),
			quiet.codemodeFailure({ content: [] }),
		],
		mcp: quiet.mcpLabel("mcp__docs__search"),
		votes: [quiet.scriptVotes("看一下 README 文件"), quiet.scriptVotes("帮我把这个函数拆开"), quiet.scriptVotes("123 !!"), quiet.scriptVotes("")],
		pinned: ["en", "zh", "fr", undefined].map(quiet.pinnedLanguage),
		path: quiet.shortenPath(`${process.env.HOME}/x/y`),
	};
}

function mousePure(quiet) {
	const tail = { truncateToWidth: (text) => text, wrapTextWithAnsi: (line) => [line] };
	const hit = [];
	const row = new quiet.RenderedRow(tail);
	const passage = { text: "第一行正文\n第二行正文", head: "段落标题" };
	const build = (open) => {
		const passageRow = { para: passage, open, act: () => { passageRow.open = !passageRow.open; hit.push("para"); }, tint: (text) => text };
		row.setRows(["纯文本行", { text: "可点的行", act: () => hit.push("text") }, passageRow], 0);
	};
	const press = (y, button = "left", type = "click") => row.handleMouse({ type, button, x: 1, y, width: 60, height: 8, shift: false, alt: false, ctrl: false });
	const sweep = () => {
		const height = row.render(60).length;
		const handled = [];
		let threw = null;
		for (let y = -3; y <= height + 40; y++) {
			try {
				if (press(y)?.handled) handled.push(y);
			} catch (error) {
				threw = String(error);
			}
		}
		return { height, handled, threw };
	};
	build(true);
	const open = sweep();
	build(true);
	row.render(60);
	const bodyHandled = press(3)?.handled ?? null;
	row.invalidate();
	const shut = sweep();
	const others = [press(1, "right"), press(1, "left", "scroll"), press(1, "middle")].map((result) => result?.handled ?? null);
	row.setRows(["换了内容还没渲染"], 0);
	const stale = press(0)?.handled ?? null;
	return { open, bodyHandled, shut, hit, others, stale };
}

const call = (id, name, args) => ({ type: "toolCall", id, name, arguments: args });
const thinking = (text) => ({ type: "thinking", thinking: text });
const said = (text) => ({ type: "text", text });

function loopPure(quiet) {
	const log = new quiet.LoopLog(() => 0);
	const plain = { fg: (_color, text) => text, bold: (text) => text };
	const history = [
		{ role: "assistant", content: [thinking(" 先想一步\n\n 再想一步 "), call("a", "bash", {})], stopReason: "stop" },
		{ role: "toolResult", toolCallId: "a", isError: false },
		{ role: "assistant", content: [thinking("第二步"), call("b", "mcp__docs__search", {})], stopReason: "stop" },
		{ role: "assistant", content: [thinking("收尾前的思考"), said("答案")], stopReason: "stop" },
	];
	log.rebuild([
		{ timestamp: "2026-11-29T10:00:00.000Z", message: history[0] },
		{ timestamp: "2026-11-29T10:00:05.000Z", message: history[1] },
		{ timestamp: "2026-11-29T10:00:30.000Z", message: history[2] },
		{ timestamp: "2026-11-29T10:01:02.000Z", message: { role: "toolResult", toolCallId: "b", isError: true } },
		{ timestamp: "2026-11-29T10:01:30.000Z", message: history[3] },
	]);
	const loop = log.loops[0];
	return {
		passage: [quiet.passageText("  先想一步  \n\n  再想一步  "), quiet.passageText("x".repeat(quiet.LOOP_PASSAGE_CHARS + 5)).length, quiet.passageText(7)],
		counts: [quiet.countThoughts(loop), quiet.countFailed(loop), quiet.loopFoldable(loop), quiet.loopSpan(loop, 0)],
		overview: [quiet.loopOverview(loop, false, 0, plain, "zh"), quiet.loopOverview(loop, true, 0, plain, "en")],
		live: (() => {
			const fresh = new quiet.LoopLog(() => 7_000);
			fresh.calls({ content: [call("c", "bash", {})] });
			return [quiet.loopOverview(fresh.currentLoop(), false, 7_000, plain, "zh"), fresh.started("c", "bash") && quiet.loopOverview(fresh.currentLoop(), false, 8_500, plain, "en")];
		})(),
	};
}

function harness(quiet, kit, shell, clock) {
	const handlers = {};
	const pi = {
		registerToolRenderer: (candidate) => {
			shell.resolver = candidate;
		},
		on: (event, handler) => {
			(handlers[event] ??= []).push(handler);
			return () => {};
		},
		getSettings: () => shell.settings,
	};
	const ctx = {
		ui: {
			setHiddenThinkingLabel: (label) => shell.labels.push(label),
			onTerminalInput: (handler) => {
				shell.input = handler;
			},
			getToolsExpanded: () => shell.toolsExpanded,
		},
		sessionManager: {
			buildContextEntries: () => shell.branch,
			getBranch: () => {
				shell.wholeBranch = (shell.wholeBranch ?? 0) + 1;
				return shell.branch;
			},
		},
	};
	const loop = quiet.wireLoop(pi, () => clock.at);
	quiet.registerQuiet(pi, { truncateToWidth: kit.piTui.truncateToWidth, wrapTextWithAnsi: kit.piTui.wrapTextWithAnsi }, loop);
	const emit = (event, payload) => {
		for (const handler of handlers[event] ?? []) handler(payload, ctx);
	};
	const row = (id, name, args, kind = "builtin") => {
		const native = definition(kit, kind, name);
		const component = new kit.pi.ToolExecutionComponent(name, id, args, { outputPad: 1 }, shell.resolver(name, () => native), { requestRender() {} }, cwd);
		const click = (y) => {
			component.render(100);
			return component.handleMouse({ type: "click", button: "left", x: 2, y, width: 100, height: 400, screenX: 2, screenY: y, shift: false, alt: false, ctrl: false });
		};
		return {
			component,
			begin: () => {
				component.markExecutionStarted();
				component.setArgsComplete();
			},
			finish: (text, isError = false) => component.updateResult(textResult(text, isError), false),
			expand: (open) => component.setExpanded(open),
			click,
			snapshot: () => snapshot(component),
		};
	};
	const stream = (content) => emit("message_update", { message: { role: "assistant", content } });
	const finish = (content, stopReason = "stop") => {
		const message = { role: "assistant", content, stopReason };
		emit("message_end", { message });
		return message;
	};
	const ask = (text) => emit("message_start", { message: { role: "user", content: [said(text)] } });
	const begin = (id, name) => emit("tool_execution_start", { toolCallId: id, toolName: name, args: {} });
	const done = (id, isError = false) => emit("tool_execution_end", { toolCallId: id, toolName: "x", result: { content: [] }, isError });
	const settle = () => emit("agent_end", {});
	const both = (one, two) => ({ one: one.snapshot(), two: two.snapshot() });
	const sweep = (...handles) => {
		let clicks = 0;
		let threw = null;
		for (const handle of handles) {
			for (let round = 0; round < 3; round++) {
				for (let y = -2; y <= 60; y++) {
					try {
						handle.click(y);
						clicks++;
					} catch (error) {
						threw = String(error?.stack ?? error).slice(0, 300);
					}
				}
			}
		}
		return { clicks, threw };
	};
	return { emit, row, stream, finish, ask, begin, done, settle, both, sweep };
}

async function fold(quiet, kit, spec) {
	const out = {};
	const clock = { at: 1_700_000_000_000 };
	const shell = { settings: { hideThinkingBlock: true }, toolsExpanded: false, labels: [], input: null, branch: [], resolver: null };
	const h = harness(quiet, kit, shell, clock);
	h.emit("session_start", { type: "session_start", reason: "startup" });
	h.ask("看看仓库");
	const first = [thinking("先看目录结构\n\n再决定读哪个文件"), call("t1", "bash", { command: "sleep 4; echo X; exit 5" })];
	h.stream([first[0]]);
	h.stream(first);
	const T1 = h.row("t1", "bash", first[1].arguments);
	out.streaming = T1.snapshot();
	T1.begin();
	const firstMessage = h.finish(first);
	out.firstMessage = T1.snapshot();
	h.begin("t1", "bash");
	out.running = T1.snapshot();
	clock.at += 3000;
	h.done("t1");
	T1.finish(OUTPUT);
	out.between = T1.snapshot();
	clock.at += 30_000;
	const second = [thinking("第二步:读文件"), call("t2", "read", { path: "/home/remedy/workspace/x.ts", offset: 1, limit: 200 })];
	h.stream(second);
	const T2 = h.row("t2", "read", second[1].arguments);
	T2.begin();
	const secondMessage = h.finish(second);
	out.twoTools = h.both(T1, T2);
	h.begin("t2", "read");
	clock.at += 29_000;
	h.done("t2", true);
	T2.finish("cat: /none: No such file or directory\nExit code: 1", true);
	out.failed = T2.snapshot();
	const third = [thinking("答案前的最后一段思考\n\n还要再想一句"), said("这就是答案")];
	h.stream(third);
	const thirdMessage = h.finish(third);
	out.closed = h.both(T1, T2);
	out.overviewClickHandled = T2.click(1);
	out.opened = h.both(T1, T2);
	out.tailHeadHandled = T2.click(4);
	out.tailOpen = T2.snapshot();
	out.tailBodyHandled = T2.click(5) ?? null;
	out.tailShut = T2.snapshot();
	out.passageClickHandled = T1.click(2);
	out.passageOpen = T1.snapshot();
	out.bodyClickHandled = T1.click(3);
	out.bodyShut = T1.snapshot();
	T1.click(2);
	out.callAfterPassageHandled = T1.click(4) ?? null;
	out.callAfterPassageExpanded = T1.snapshot();
	T1.expand(false);
	T1.click(2);
	out.passageShut = T1.snapshot();
	out.headClickHandled = T1.click(1);
	out.reclosed = h.both(T1, T2);
	T2.click(1);
	shell.toolsExpanded = true;
	T1.expand(true);
	T2.expand(true);
	out.forcedOpen = h.both(T1, T2);
	T1.expand(false);
	T2.expand(false);
	shell.toolsExpanded = false;
	out.unforced = h.both(T1, T2);
	shell.settings.hideThinkingBlock = false;
	shell.input?.();
	await sleep(30);
	out.thinkingVisible = h.both(T1, T2);
	shell.settings.hideThinkingBlock = true;
	shell.input?.();
	await sleep(30);
	out.thinkingHidden = h.both(T1, T2);
	h.settle();
	h.ask("再来");
	const solo = [call("t3", "bash", { command: "echo hi" })];
	h.stream(solo);
	const T3 = h.row("t3", "bash", solo[0].arguments);
	T3.begin();
	h.finish(solo);
	h.begin("t3", "bash");
	h.done("t3");
	T3.finish("hi");
	out.singleTool = T3.snapshot();
	h.settle();
	const mixed = [call("t5", "bash", { command: "echo five" }), call("t6", "todo", { op: "add" })];
	h.stream(mixed);
	const T5 = h.row("t5", "bash", mixed[0].arguments);
	const T6 = h.row("t6", "todo", mixed[1].arguments, "custom");
	T5.begin();
	T6.begin();
	h.finish(mixed);
	h.begin("t5", "bash");
	h.done("t5");
	T5.finish("five");
	out.opaqueTail = h.both(T5, T6);
	h.begin("t6", "todo");
	clock.at += 3000;
	await sleep(spec.tickWait ?? 1100);
	out.opaqueRunning = T5.snapshot();
	h.done("t6");
	T5.click(1);
	out.opaqueOpen = h.both(T5, T6);
	h.settle();
	const kept = [call("t7", "bash", { command: "echo seven" })];
	h.stream(kept);
	const T7 = h.row("t7", "bash", kept[0].arguments);
	T7.begin();
	h.finish(kept);
	h.begin("t7", "bash");
	h.done("t7");
	T7.finish("seven");
	const broken = [call("t8", "bash", { command: "echo eight" })];
	h.stream(broken);
	const T8 = h.row("t8", "bash", broken[0].arguments);
	T8.begin();
	h.finish(broken, "error");
	T8.finish("Error: boom", true);
	out.unexecuted = h.both(T7, T8);
	const T9 = h.row("unknown", "bash", { command: "echo hi" });
	T9.begin();
	T9.finish("hi");
	out.unknown = T9.snapshot();
	h.settle();
	h.ask("长思考");
	const long = [thinking(Array.from({ length: 60 }, (_, index) => `第 ${index + 1} 行思考`).join("\n")), call("t10", "bash", { command: "echo ten" })];
	h.stream(long);
	const T10 = h.row("t10", "bash", long[1].arguments);
	T10.begin();
	h.finish(long);
	h.begin("t10", "bash");
	h.done("t10");
	T10.finish("ten");
	h.finish([said("完")]);
	out.longClickHandled = T10.click(1);
	out.longShut = T10.snapshot();
	T10.click(2);
	out.longOpen = T10.snapshot();
	out.longSwept = h.sweep(T10);
	h.settle();
	h.ask("边做边说");
	const lead = [thinking("先看一眼现状"), call("t11", "bash", { command: "echo eleven" })];
	h.stream(lead);
	const T11 = h.row("t11", "bash", lead[1].arguments);
	T11.begin();
	const leadMessage = h.finish(lead);
	h.begin("t11", "bash");
	h.done("t11");
	T11.finish("eleven");
	const narrated = [thinking("漏了路径参数"), said("上一次写入漏了路径,重写。"), call("t12", "write", { path: "/home/remedy/workspace/x.ts", content: "x" })];
	h.stream(narrated.slice(0, 2));
	h.stream(narrated);
	const T12 = h.row("t12", "write", narrated[2].arguments);
	T12.begin();
	const narratedMessage = h.finish(narrated);
	h.begin("t12", "write");
	h.done("t12");
	T12.finish("ok");
	const more = [thinking("接着检查一遍"), call("t13", "bash", { command: "echo thirteen" })];
	h.stream(more);
	const T13 = h.row("t13", "bash", more[1].arguments);
	T13.begin();
	const moreMessage = h.finish(more);
	h.begin("t13", "bash");
	h.done("t13");
	T13.finish("thirteen");
	const twice = [thinking("换第二个文件"), said("第二个文件也漏了。"), call("t14", "write", { path: "/home/remedy/workspace/y.ts", content: "y" }), thinking("顺手跑一下测试"), said("再跑一遍测试。"), call("t15", "bash", { command: "echo fifteen" })];
	h.stream(twice.slice(0, 2));
	h.stream(twice.slice(0, 4));
	h.stream(twice);
	const T14 = h.row("t14", "write", twice[2].arguments);
	T14.begin();
	const T15 = h.row("t15", "bash", twice[5].arguments);
	T15.begin();
	const twiceMessage = h.finish(twice);
	h.begin("t14", "write");
	h.begin("t15", "bash");
	h.done("t14");
	T14.finish("ok");
	h.done("t15");
	T15.finish("fifteen");
	const narratedRows = () => ({ lead: T11.snapshot(), mid: T12.snapshot(), tail: T13.snapshot(), fourth: T14.snapshot(), last: T15.snapshot() });
	out.narrated = narratedRows();
	T13.click(1);
	out.narratedOpen = narratedRows();
	T11.click(1);
	out.narratedLeadOpen = T11.snapshot();
	h.settle();
	h.ask("只回答");
	const plain = [thinking("这一问不用调工具"), said("答完了")];
	h.stream(plain);
	const plainMessage = h.finish(plain);
	out.crossTurn = narratedRows();
	shell.branch = [
		{ timestamp: "2026-11-29T10:00:00.000Z", message: { role: "user", content: [said("看看仓库")] } },
		{ timestamp: "2026-11-29T10:00:10.000Z", message: firstMessage },
		{ timestamp: "2026-11-29T10:00:15.000Z", message: { role: "toolResult", toolCallId: "t1", isError: false } },
		{ timestamp: "2026-11-29T10:00:40.000Z", message: secondMessage },
		{ timestamp: "2026-11-29T10:01:12.000Z", message: { role: "toolResult", toolCallId: "t2", isError: true } },
		{ timestamp: "2026-11-29T10:01:20.000Z", message: thirdMessage },
		{ timestamp: "2026-11-29T10:02:00.000Z", message: { role: "user", content: [said("边做边说")] } },
		{ timestamp: "2026-11-29T10:02:10.000Z", message: leadMessage },
		{ timestamp: "2026-11-29T10:02:12.000Z", message: { role: "toolResult", toolCallId: "t11", isError: false } },
		{ timestamp: "2026-11-29T10:02:20.000Z", message: narratedMessage },
		{ timestamp: "2026-11-29T10:02:22.000Z", message: { role: "toolResult", toolCallId: "t12", isError: false } },
		{ timestamp: "2026-11-29T10:02:30.000Z", message: moreMessage },
		{ timestamp: "2026-11-29T10:02:32.000Z", message: { role: "toolResult", toolCallId: "t13", isError: false } },
		{ timestamp: "2026-11-29T10:02:40.000Z", message: twiceMessage },
		{ timestamp: "2026-11-29T10:02:42.000Z", message: { role: "toolResult", toolCallId: "t14", isError: false } },
		{ timestamp: "2026-11-29T10:02:43.000Z", message: { role: "toolResult", toolCallId: "t15", isError: false } },
		{ timestamp: "2026-11-29T10:02:50.000Z", message: { role: "user", content: [said("只回答")] } },
		{ timestamp: "2026-11-29T10:03:00.000Z", message: plainMessage },
	];
	const freshShell = { ...shell, settings: { ...shell.settings }, labels: [], input: null, branch: [...shell.branch] };
	const fresh = harness(quiet, kit, freshShell, clock);
	const R1 = fresh.row("t1", "bash", first[1].arguments);
	R1.begin();
	R1.finish(OUTPUT);
	const R2 = fresh.row("t2", "read", second[1].arguments);
	R2.begin();
	R2.finish("cat: /none: No such file or directory\nExit code: 1", true);
	const Q1 = fresh.row("t11", "bash", lead[1].arguments);
	Q1.begin();
	Q1.finish("eleven");
	const Q2 = fresh.row("t12", "write", narrated[2].arguments);
	Q2.begin();
	Q2.finish("ok");
	const Q3 = fresh.row("t13", "bash", more[1].arguments);
	Q3.begin();
	Q3.finish("thirteen");
	const Q4 = fresh.row("t14", "write", twice[2].arguments);
	Q4.begin();
	Q4.finish("ok");
	const Q5 = fresh.row("t15", "bash", twice[5].arguments);
	Q5.begin();
	Q5.finish("fifteen");
	out.beforeReload = fresh.both(R1, R2);
	fresh.emit("session_start", { type: "session_start", reason: "reload" });
	out.rebuilt = fresh.both(R1, R2);
	out.narratedRebuilt = { lead: Q1.snapshot(), mid: Q2.snapshot(), tail: Q3.snapshot(), fourth: Q4.snapshot(), last: Q5.snapshot() };
	out.swept = fresh.sweep(R1, R2, Q1, Q3);
	const { AssistantMessageComponent } = await loadPiModule("dist/modes/interactive/components/assistant-message.js");
	const premise = (label) => new AssistantMessageComponent({ role: "assistant", content: [thinking("一段思考"), said("正文")], stopReason: "stop" }, true, undefined, label, 1, []).render(100).filter((line) => line.trim()).length;
	const engShell = { settings: { hideThinkingBlock: true }, toolsExpanded: false, labels: [], input: null, branch: [], resolver: null };
	const eng = harness(quiet, kit, engShell, clock);
	eng.emit("session_start", { type: "session_start", reason: "startup" });
	eng.ask("take a look at the repo");
	const abroad = [thinking("check the tree first"), call("u1", "bash", { command: "echo one" })];
	eng.stream(abroad);
	const U1 = eng.row("u1", "bash", abroad[1].arguments);
	U1.begin();
	const abroadMessage = eng.finish(abroad);
	out.english = U1.snapshot();
	engShell.settings.quietTui = { language: "zh" };
	U1.component.invalidate();
	out.pinned = U1.snapshot();
	delete engShell.settings.quietTui;
	engShell.branch = [
		{ timestamp: "2026-11-29T11:00:00.000Z", message: { role: "user", content: [said("please continue in English")] } },
		{ timestamp: "2026-11-29T11:00:10.000Z", message: abroadMessage },
		{ timestamp: "2026-11-29T11:00:12.000Z", message: { role: "toolResult", toolCallId: "u1", isError: false } },
	];
	const englishShell = { ...engShell, settings: { hideThinkingBlock: true }, labels: [], branch: [...engShell.branch] };
	const english = harness(quiet, kit, englishShell, clock);
	const E1 = english.row("u1", "bash", abroad[1].arguments);
	E1.begin();
	E1.finish("one");
	english.emit("session_start", { type: "session_start", reason: "reload" });
	out.englishRebuilt = E1.snapshot();
	out.labels = [...shell.labels, ...freshShell.labels];
	out.wholeBranchReads = [shell, freshShell, engShell, englishShell].map((one) => one.wholeBranch ?? 0);
	out.piPremise = { blank: premise(""), labelled: premise("Thinking...") };
	out.labels = [...shell.labels, ...freshShell.labels];
	return out;
}

const scenarioPure = async (source, tag) => {
	const quiet = await loadQuiet(source, tag);
	return { ...(await pure(source)), loop: loopPure(quiet), mouse: mousePure(quiet) };
};
const variantBatch = async (spec, play) => {
	const variants = {};
	for (const [name, source] of Object.entries(spec.sources ?? {})) {
		try {
			variants[name] = await play(source, name);
		} catch (error) {
			variants[name] = { crashed: String(error?.stack ?? error).slice(0, 600) };
		}
	}
	return variants;
};
let out = {};
if (scenario === "pure") out = { pure: await scenarioPure() };
if (scenario === "pure-variants") out = { variants: await variantBatch(spec, scenarioPure) };
if (scenario === "render") {
	const [resolver, kit] = await Promise.all([captureResolver(), loadPi()]);
	out = { results: Object.fromEntries(spec.scenes.map((scene) => [scene.name, play(kit, scene, resolver)])) };
}
if (scenario === "export") {
	const [resolver, kit] = await Promise.all([captureResolver(), loadPi()]);
	out = { pages: Object.fromEntries(spec.scenes.map((scene) => [scene.name, exportPage(kit, scene, resolver)])) };
}
if (scenario === "fold") {
	const kit = await loadPi();
	if (!spec.sources) out.fold = await fold(await loadQuiet(), kit, spec);
	else out.variants = await variantBatch(spec, async (source, tag) => fold(await loadQuiet(source, tag), kit, spec));
}
process.stdout.write(JSON.stringify(out));
