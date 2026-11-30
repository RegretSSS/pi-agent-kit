import { homedir } from "node:os";
import type { ExtensionAPI, ExtensionUIContext, ToolRenderers } from "@earendil-works/pi-coding-agent";
import type { Component, TuiMouseEvent, TuiMouseEventResult } from "@earendil-works/pi-tui";

export const BUILTIN_TOOLS = new Set(["bash", "powershell", "read", "edit", "write", "grep", "find", "ls", "codemode"]);
export const MCP_PREFIX = "mcp__";
export const RUNNING_PREVIEW_ROWS = 3;
export const ARG_VALUE_CHARS = 60;
export const SHELL_PROMPTS: Record<string, string> = { bash: "$", powershell: "PS>" };
const OPERATING_SYSTEM_SEQUENCES = /\x1b\][^\x07]*(?:\x07|\x1b\\)/g;
const CONTROL_SEQUENCES = /\x1b\[[0-?]*[ -/]*[@-~]|\x1b[()][0-2A-Z]/g;
const LEFTOVER_CONTROL_CHARS = /[\x00-\x08\x0B-\x1F\x7F]/g;
const BLANK_RUNS = /\s+/g;
const ANY_BLANK = /\s/;
const ANY_VISIBLE = /\S/;
const CODEMODE_HEADER = /^(?:Script (?:completed|failed|error:)|Output:|Wall time [\d.]+ seconds)$/;
const CODEMODE_OPTIONS_LINE = /^\/\/ @options:/;
const NESTED_STATUS = new Map<string, readonly [string, string]>([["running", ["warning", "…"]], ["ok", ["success", "✓"]], ["error", ["error", "✗"]], ["cancelled", ["muted", "⊘"]]]);
const RUNNING_MARK: readonly [string, string] = ["warning", "…"];
export const LOOP_STEP_CAP = 1000;
export const LOOP_ORPHAN_CAP = 6000;
export const LOOP_PASSAGE_CHARS = 4000;
export const LOOP_PASSAGE_ROWS = 40;
export const LOOP_TICK_MS = 1000;
export const LOOP_TICK_CAP = 3600;

export class DelegateToDefault extends Error {
	constructor(slot: "renderCall" | "renderResult") {
		super(`quiet-tui: ${slot} 委托 pi 默认渲染`);
	}
}

type RenderCall = NonNullable<ToolRenderers["renderCall"]>;
export type RenderContext = Parameters<RenderCall>[2];
type ThemeLike = { fg(color: string, text: string): string; bold(text: string): string };
type Tail = { truncateToWidth(text: string, maxWidth: number, ellipsis?: string): string; wrapTextWithAnsi(text: string, width: number): string[] };
type Theme = Parameters<RenderCall>[1];
export type Passage = { text: string; head: string };
export type LoopStep = {
	id: string;
	name: string;
	loop: Loop;
	above: Passage[];
	below: Passage[];
	openAbove: Set<number> | undefined;
	openBelow: Set<number> | undefined;
	flips: { above: (() => void)[]; below: (() => void)[] } | undefined;
	startedAt: number | undefined;
	endedAt: number | undefined;
	isError: boolean;
	invalidate: (() => void) | undefined;
};
export type Loop = { key: string; steps: LoopStep[]; closed: boolean; open: boolean; flip: () => void };
export type LoopAccess = { log: LoopLog; folding: () => boolean; forceOpen: () => boolean; now: () => number };
type Host = Pick<ExtensionAPI, "on" | "getSettings">;
export type NestedCall = { name?: unknown; status?: unknown; durationMs?: unknown };
type ResultLike = { content: Array<{ type: string; text?: string }>; details?: { calls?: NestedCall[] } };
type ContextLike = Pick<RenderContext, "argsComplete" | "isPartial" | "isError" | "durationMs" | "outputPad" | "expanded">;

export function sanitizeInline(text: string): string {
	return text.replace(OPERATING_SYSTEM_SEQUENCES, "").replace(CONTROL_SEQUENCES, "").replace(LEFTOVER_CONTROL_CHARS, "").replace(BLANK_RUNS, " ").trim();
}

function stringifyScalar(value: unknown): string {
	if (typeof value === "string") return value;
	try {
		return JSON.stringify(value) ?? String(value);
	} catch {
		return "[…]";
	}
}

function clip(flat: string): string {
	const points = Array.from(flat);
	return points.length > ARG_VALUE_CHARS ? `${points.slice(0, ARG_VALUE_CHARS - 1).join("")}…` : flat;
}

export function shortenValue(value: unknown): string {
	const raw = stringifyScalar(value);
	const flat = sanitizeInline(raw);
	if (!flat) return '""';
	const body = clip(flat);
	return typeof value === "string" && ANY_BLANK.test(raw) ? `"${body}"` : body;
}

export function compactArgs(args: unknown): string {
	if (args === null || typeof args !== "object" || Array.isArray(args)) return shortenValue(args);
	const parts: string[] = [];
	for (const [key, value] of Object.entries(args)) {
		if (value === undefined || value === null) continue;
		parts.push(`${sanitizeInline(key)}=${shortenValue(value)}`);
	}
	return parts.join(" ");
}

export function shortenPath(path: string): string {
	const home = homedir();
	return home && path.startsWith(home) ? `~${path.slice(home.length)}` : path;
}

export function mcpLabel(toolName: string): string {
	return toolName.slice(MCP_PREFIX.length).replace("__", "/");
}

export function callSummary(toolName: string, args: unknown, theme: ThemeLike): string {
	const record = args !== null && typeof args === "object" && !Array.isArray(args) ? (args as Record<string, unknown>) : {};
	const title = (label: string) => theme.fg("toolTitle", theme.bold(label));
	const accent = (text: string) => theme.fg("accent", text);
	const plain = (text: string) => theme.fg("toolOutput", text);
	const text = (value: unknown, fallback: string) => sanitizeInline(String(value ?? "")) || fallback;
	if (toolName in SHELL_PROMPTS) {
		const timeout = typeof record.timeout === "number" ? plain(` (timeout ${record.timeout}s)`) : "";
		return `${title(SHELL_PROMPTS[toolName])} ${title(text(record.command, "..."))}${timeout}`;
	}
	if (toolName === "read") {
		const offset = typeof record.offset === "number" && record.offset > 0 ? record.offset : 1;
		const ranged = record.offset !== undefined || record.limit !== undefined;
		const range = ranged ? theme.fg("warning", `:${offset}${typeof record.limit === "number" ? `-${offset + record.limit - 1}` : ""}`) : "";
		return `${title("read")} ${accent(shortenPath(text(record.path, "...")))}${range}`;
	}
	if (toolName === "edit" || toolName === "write" || toolName === "ls") return `${title(toolName)} ${accent(shortenPath(text(record.path, ".")))}`;
	if (toolName === "grep" || toolName === "find") {
		const pattern = text(record.pattern, "");
		const glob = typeof record.glob === "string" ? plain(` (${sanitizeInline(record.glob)})`) : "";
		return `${title(toolName)} ${accent(toolName === "grep" ? `/${pattern}/` : pattern)}${plain(` in ${shortenPath(text(record.path, "."))}`)}${glob}`;
	}
	if (toolName === "codemode") {
		const lines = scriptLines(record.code);
		const rest = lines.length - 1;
		return `${title("codemode")} ${plain(clip(sanitizeInline(lines[0] ?? "")) || "…")}${rest > 0 ? theme.fg("muted", ` (+${rest} lines)`) : ""}`;
	}
	return `${title(toolName.startsWith(MCP_PREFIX) ? mcpLabel(toolName) : toolName)} ${plain(compactArgs(args))}`;
}

export function scriptLines(code: unknown): string[] {
	if (typeof code !== "string") return [];
	return meaningfulLines(code).filter((line) => !CODEMODE_OPTIONS_LINE.test(line));
}

export function formatDuration(ms: number): string {
	if (ms < 59_950) return `${(ms / 1000).toFixed(1)}s`;
	const totalSeconds = Math.round(ms / 1000);
	if (totalSeconds < 3600) return `${Math.floor(totalSeconds / 60)}m ${totalSeconds % 60}s`;
	const totalMinutes = Math.round(ms / 60_000);
	return `${Math.floor(totalMinutes / 60)}h ${totalMinutes % 60}m`;
}

export function statusSuffix(context: Pick<ContextLike, "argsComplete" | "isPartial" | "isError" | "durationMs">, theme: ThemeLike): string {
	if (!context.argsComplete) return theme.fg("muted", " …");
	if (context.isPartial) return "";
	const mark = theme.fg(context.isError ? "error" : "success", context.isError ? " ✗" : " ✓");
	return context.durationMs === undefined ? mark : `${mark} ${theme.fg("muted", formatDuration(context.durationMs))}`;
}

export function resultText(result: ResultLike): string {
	return result.content.find((part) => part.type === "text" && part.text)?.text ?? "";
}

function meaningfulLines(text: string): string[] {
	return text.split("\n").map((line) => line.trimEnd()).filter((line) => line.trim());
}

export function tailLines(text: string, rows: number): string[] {
	return meaningfulLines(text).slice(-rows);
}

export function firstLine(text: string): string {
	return meaningfulLines(text)[0] ?? "";
}

export function foldedResultLines(result: ResultLike, context: Pick<ContextLike, "isPartial" | "isError">, theme: ThemeLike): string[] {
	if (context.isPartial) return tailLines(resultText(result), RUNNING_PREVIEW_ROWS).map((line) => theme.fg("toolOutput", sanitizeInline(line)));
	if (context.isError) return [theme.fg("error", sanitizeInline(firstLine(resultText(result))) || theme.fg("error", "✗"))];
	return [];
}

function nestedCalls(result: ResultLike): NestedCall[] {
	return Array.isArray(result.details?.calls) ? result.details.calls : [];
}

function nestedDuration(ms: unknown): string {
	return typeof ms === "number" && ms > 0 ? (ms < 1000 ? `${Math.round(ms)}ms` : formatDuration(ms)) : "";
}

export function nestedCallProgress(calls: NestedCall[], theme: ThemeLike): string {
	if (calls.length === 0) return "";
	let failed = 0;
	for (const call of calls) if (call?.status === "error") failed++;
	const last = calls[calls.length - 1] ?? {};
	const [color, icon] = NESTED_STATUS.get(String(last.status)) ?? RUNNING_MARK;
	const duration = nestedDuration(last.durationMs);
	return `${theme.fg("muted", `${calls.length} call${calls.length === 1 ? "" : "s"}`)} · ${theme.fg(color, icon)} ${theme.fg("toolOutput", sanitizeInline(String(last.name ?? "?")))}${duration ? ` ${theme.fg("muted", duration)}` : ""}${failed > 0 ? ` ${theme.fg("error", `· ${failed} failed`)}` : ""}`;
}

export function codemodeFailure(result: ResultLike): string {
	for (const part of result.content) {
		if (part.type !== "text" || !part.text) continue;
		for (const raw of part.text.split("\n")) {
			const line = sanitizeInline(raw);
			if (line && !CODEMODE_HEADER.test(line)) return line;
		}
	}
	return "";
}

export function codemodeResultLines(result: ResultLike, context: Pick<ContextLike, "isPartial" | "isError">, theme: ThemeLike): string[] {
	if (context.isPartial) {
		const progress = nestedCallProgress(nestedCalls(result), theme);
		return progress ? [progress] : tailLines(resultText(result), RUNNING_PREVIEW_ROWS).map((line) => theme.fg("toolOutput", sanitizeInline(line)));
	}
	if (context.isError) return [theme.fg("error", codemodeFailure(result) || "✗")];
	return [];
}

export function takesOver(toolName: string, base: ToolRenderers | undefined): boolean {
	if (BUILTIN_TOOLS.has(toolName) || toolName.startsWith(MCP_PREFIX)) return true;
	return !base?.renderCall && !base?.renderResult;
}

export function passageText(raw: unknown): string {
	if (typeof raw !== "string") return "";
	const text = meaningfulLines(raw).map((line) => line.trim()).join("\n");
	return text.length > LOOP_PASSAGE_CHARS ? `${text.slice(0, LOOP_PASSAGE_CHARS)}…` : text;
}

function toPassage(text: string): Passage {
	return { text, head: text.split("\n", 1)[0] };
}

type Block = { type?: unknown; id?: unknown; name?: unknown; thinking?: unknown; text?: unknown };

function blocks(message: unknown): Block[] {
	const content = (message as { content?: unknown } | null)?.content;
	return Array.isArray(content) ? (content as Block[]) : [];
}

function speaks(block: Block | undefined): boolean {
	return block?.type === "text" && typeof block.text === "string" && ANY_VISIBLE.test(block.text);
}

export function countThoughts(loop: Loop): number {
	let total = 0;
	for (const step of loop.steps) total += step.above.length + step.below.length;
	return total;
}

export function countFailed(loop: Loop): number {
	let total = 0;
	for (const step of loop.steps) if (step.isError) total++;
	return total;
}

export function loopFoldable(loop: Loop): boolean {
	return loop.steps.length + countThoughts(loop) >= 2;
}

export type Language = "zh" | "en";
export const LOOP_WORDS: Record<Language, { thoughts: string; tools: string }> = { zh: { thoughts: "思考", tools: "工具" }, en: { thoughts: "Thinking", tools: "Tools" } };
const HAN = /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/g;
const LATIN = /[A-Za-z]/g;

export function scriptVotes(text: string): { han: number; latin: number } {
	return { han: text.match(HAN)?.length ?? 0, latin: text.match(LATIN)?.length ?? 0 };
}

export function pinnedLanguage(value: unknown): Language | undefined {
	return value === "zh" || value === "en" ? value : undefined;
}

export function runningStep(loop: Loop): LoopStep | undefined {
	return loop.steps.findLast((step) => step.startedAt !== undefined && step.endedAt === undefined);
}

export function loopSpan(loop: Loop, now: number): number | undefined {
	const first = loop.steps.find((step) => step.startedAt !== undefined)?.startedAt;
	const last = loop.steps.findLast((step) => step.endedAt !== undefined)?.endedAt;
	return first === undefined || last === undefined ? undefined : Math.max(0, last - first);
}

export function loopOverview(loop: Loop, expanded: boolean, now: number, theme: ThemeLike, language: Language): string {
	const muted = (text: string) => theme.fg("muted", text);
	const thoughts = countThoughts(loop);
	const words = LOOP_WORDS[language];
	const body = thoughts > 0 ? `${words.thoughts} ×${thoughts} · ${words.tools} ×${loop.steps.length}` : `${words.tools} ×${loop.steps.length}`;
	let progress = muted("…");
	if (loop.closed) {
		const span = loopSpan(loop, now);
		if (span !== undefined) progress = muted(formatDuration(span));
	} else {
		const last = runningStep(loop);
		if (last) progress = theme.fg("warning", `${toolLabel(last.name)} ${formatDuration(Math.max(0, now - last.startedAt!))}`);
	}
	const failed = countFailed(loop);
	return `${muted(expanded ? "▾" : "▸")} ${muted(body)} · ${progress}${failed > 0 ? ` ${theme.fg("error", `✗ ${failed}`)}` : ""}`;
}

function toolLabel(name: string): string {
	return name.startsWith(MCP_PREFIX) ? mcpLabel(name) : name;
}

export function segmentFlip(step: LoopStep, side: "above" | "below", index: number): () => void {
	const flips = (step.flips ??= { above: [], below: [] })[side];
	return (flips[index] ??= () => {
		const open = side === "above" ? (step.openAbove ??= new Set<number>()) : (step.openBelow ??= new Set<number>());
		if (!open.delete(index)) open.add(index);
		step.invalidate?.();
	});
}

export class LoopLog {
	steps = new Map<string, LoopStep>();
	loops: Loop[] = [];
	orphans = new Map<string, () => void>();
	private opaque = new Set<string>();
	private owned = new Set<string>();
	private pending = new Set<string>();
	private current: Loop | undefined;
	private recent: Loop | undefined;
	private carry: string[] = [];
	private absorbed: WeakSet<object> = new WeakSet();
	private sealed = new WeakMap<Block, Loop | null>();
	private votes = { han: 0, latin: 0 };
	private pinned: () => Language | undefined = () => undefined;
	private messageAt: number | undefined;
	private clock: () => number;

	constructor(clock: () => number = Date.now) {
		this.clock = clock;
	}

	private makeLoop(key: string): Loop {
		const loop: Loop = { key, steps: [], closed: false, open: false, flip: () => this.flip(loop) };
		this.loops.push(loop);
		return loop;
	}

	private flip(loop: Loop) {
		loop.open = !loop.open;
		this.refresh(loop);
	}

	private touch(touched: Loop[], loop: Loop | undefined) {
		if (loop && !touched.includes(loop)) touched.push(loop);
	}

	private detach(step: LoopStep): Loop {
		const former = step.loop;
		const at = former.steps.indexOf(step);
		if (at >= 0) former.steps.splice(at, 1);
		const loop: Loop = { key: step.id, steps: [step], closed: true, open: false, flip: () => this.refresh(loop) };
		step.loop = loop;
		this.loops.push(loop);
		return former;
	}

	private evict() {
		while (this.steps.size > LOOP_STEP_CAP && this.loops.length > 1 && this.loops[0] !== this.current) {
			for (const step of this.loops[0].steps) {
				this.steps.delete(step.id);
				this.pending.delete(step.id);
			}
			this.loops.shift();
		}
	}

	step(id: string, name: string): LoopStep {
		const known = this.steps.get(id);
		if (known) return known;
		this.current ??= this.makeLoop(id);
		const step: LoopStep = { id, name, loop: this.current, above: [], below: [], openAbove: undefined, openBelow: undefined, flips: undefined, startedAt: undefined, endedAt: undefined, isError: false, invalidate: undefined };
		this.current.steps.push(step);
		this.steps.set(id, step);
		this.evict();
		return step;
	}

	classify(toolName: string, owned: boolean) {
		(owned ? this.owned : this.opaque).add(toolName);
	}

	isOpaque(step: LoopStep): boolean {
		return this.opaque.has(step.name) && !this.owned.has(step.name);
	}

	firstOwned(loop: Loop): LoopStep | undefined {
		return loop.steps.find((step) => !this.isOpaque(step));
	}

	lastOwned(loop: Loop | undefined): LoopStep | undefined {
		return loop?.steps.findLast((step) => !this.isOpaque(step));
	}

	calls(message: unknown): Loop[] {
		const touched: Loop[] = [];
		for (const block of blocks(message)) {
			if (speaks(block)) this.touch(touched, this.seal(block));
			else if (block?.type === "toolCall" && typeof block.id === "string" && !this.steps.has(block.id)) this.touch(touched, this.step(block.id, String(block.name ?? "")).loop);
		}
		return touched;
	}

	message(message: object): Loop[] {
		if (this.absorbed.has(message)) return [];
		this.absorbed.add(message);
		const touched: Loop[] = [];
		const called: LoopStep[] = [];
		let pending = this.carry;
		this.carry = [];
		for (const block of blocks(message)) {
			if (block?.type === "thinking") {
				const text = passageText(block.thinking);
				if (text) pending.push(text);
			} else if (block?.type === "toolCall" && typeof block.id === "string") {
				const step = this.step(block.id, String(block.name ?? ""));
				if (pending.length > 0) step.above.push(...pending.map(toPassage));
				pending = [];
				called.push(step);
				this.touch(touched, step.loop);
			} else if (speaks(block)) {
				const open = this.groupBefore(block);
				open?.steps.at(-1)?.below.push(...pending.map(toPassage));
				pending = [];
				this.touch(touched, open);
			}
		}
		this.carry = pending;
		const stopReason = (message as { stopReason?: unknown }).stopReason;
		if (stopReason === "error" || stopReason === "aborted") {
			for (const step of called) if (step.startedAt === undefined) this.touch(touched, this.detach(step));
		}
		return touched;
	}

	private seal(block: Block): Loop | undefined {
		if (this.sealed.has(block)) return undefined;
		const loop = this.cut();
		this.sealed.set(block, loop ?? null);
		return loop;
	}

	private groupBefore(block: Block): Loop | undefined {
		return this.sealed.get(block) ?? this.seal(block) ?? this.recent;
	}

	cut(): Loop | undefined {
		const loop = this.current;
		this.current = undefined;
		if (!loop) return undefined;
		loop.closed = true;
		this.recent = loop;
		return loop;
	}

	breakOff(): Loop | undefined {
		const loop = this.close();
		this.recent = undefined;
		return loop;
	}

	private close(): Loop | undefined {
		this.carry = [];
		return this.cut();
	}

	started(id: string, name: string): Loop {
		const step = this.step(id, name);
		if (step.startedAt === undefined) step.startedAt = this.clock();
		this.pending.add(id);
		return step.loop;
	}

	ended(id: string, isError: boolean): Loop | undefined {
		this.pending.delete(id);
		const step = this.steps.get(id);
		if (!step || step.endedAt !== undefined) return undefined;
		step.endedAt = this.clock();
		step.isError = isError;
		return step.loop;
	}

	running(): boolean {
		return this.pending.size > 0;
	}

	currentLoop(): Loop | undefined {
		return this.current;
	}

	override(spy: () => Language | undefined) {
		this.pinned = spy;
	}

	hear(message: unknown): void {
		for (const block of blocks(message)) {
			if (block?.type !== "text" || typeof block.text !== "string") continue;
			const votes = scriptVotes(block.text);
			this.votes.han += votes.han;
			this.votes.latin += votes.latin;
		}
	}

	language(): Language {
		return this.pinned() ?? (this.votes.han > this.votes.latin ? "zh" : "en");
	}

	settle(): Loop[] {
		const touched: Loop[] = [];
		const stale = [...this.pending];
		this.pending.clear();
		for (const id of stale) {
			const step = this.steps.get(id);
			if (!step) continue;
			step.endedAt = this.clock();
			step.isError = true;
			if (!touched.includes(step.loop)) touched.push(step.loop);
		}
		const loop = this.close();
		if (loop && !touched.includes(loop)) touched.push(loop);
		return touched;
	}

	refresh(loop: Loop | undefined) {
		for (const step of loop?.steps ?? []) step.invalidate?.();
	}

	redraw() {
		for (const step of this.steps.values()) step.invalidate?.();
		this.flush();
	}

	orphan(id: string, invalidate: () => void) {
		if (this.orphans.size < LOOP_ORPHAN_CAP) this.orphans.set(id, invalidate);
	}

	flush() {
		const waiting = [...this.orphans.values()];
		this.orphans.clear();
		for (const invalidate of waiting) invalidate();
	}

	rebuild(entries: readonly unknown[]) {
		const waiting = [...this.orphans.values()];
		this.steps.clear();
		this.loops.length = 0;
		this.orphans.clear();
		this.pending.clear();
		this.current = undefined;
		this.recent = undefined;
		this.carry = [];
		this.messageAt = undefined;
		this.absorbed = new WeakSet<object>();
		this.sealed = new WeakMap();
		this.votes = { han: 0, latin: 0 };
		for (const entry of entries) this.replay(entry);
		this.breakOff();
		this.messageAt = undefined;
		for (const invalidate of waiting) invalidate();
	}

	private replay(entry: unknown) {
		const record = entry as { timestamp?: unknown; message?: { role?: unknown; toolCallId?: unknown; isError?: unknown } } | null;
		const message = record?.message;
		if (!message) return;
		const at = typeof record?.timestamp === "string" ? Date.parse(record.timestamp) : NaN;
		if (message.role === "assistant") {
			if (!Number.isNaN(at)) this.messageAt = at;
			this.message(message);
		} else if (message.role === "user") {
			this.breakOff();
			this.hear(message);
		}
		else if (message.role === "toolResult" && typeof message.toolCallId === "string") {
			const step = this.steps.get(message.toolCallId);
			if (!step || Number.isNaN(at)) return;
			step.startedAt ??= this.messageAt ?? at;
			step.endedAt = at;
			step.isError = message.isError === true;
		}
	}
}

export function loopMode(loop: LoopAccess, step: LoopStep): "plain" | "overview" | "hidden" | "open" {
	if (!loop.folding() || loop.log.isOpaque(step) || !loopFoldable(step.loop)) return "plain";
	if (loop.forceOpen() || step.loop.open) return "open";
	return loop.log.lastOwned(step.loop) === step ? "overview" : "hidden";
}

export type Row = string | { text: string; act?: () => void } | { para: Passage; open: boolean; act: () => void; tint: (text: string) => string };

export function pushParagraphs(rows: Row[], passages: Passage[], open: Set<number> | undefined, flipOf: (index: number) => () => void, tint: (text: string) => string): void {
	for (let index = 0; index < passages.length; index++) rows.push({ para: passages[index], open: open?.has(index) === true, act: flipOf(index), tint });
}

export class RenderedRow implements Component {
	private plan: Row[] = [];
	private pad = 0;
	private cache: { plan: Row[]; pad: number; width: number; output: string[]; hit: number[] } | undefined;
	private tail: Tail;

	constructor(tail: Tail) {
		this.tail = tail;
	}

	setLines(lines: string[], pad: number) {
		this.setRows(lines, pad);
	}

	setRows(rows: Row[], pad: number) {
		if (rows === this.plan && pad === this.pad) return;
		this.plan = rows;
		this.pad = pad;
		this.cache = undefined;
	}

	invalidate() {
		this.cache = undefined;
	}

	render(width: number): string[] {
		if (this.cache && this.cache.plan === this.plan && this.cache.pad === this.pad && this.cache.width === width) return this.cache.output;
		const room = Math.max(1, width - this.pad - 1);
		const prefix = " ".repeat(this.pad);
		const output: string[] = [];
		const hit: number[] = [];
		const emit = (index: number, text: string) => {
			output.push(prefix + this.tail.truncateToWidth(text, room, "…"));
			hit.push(index);
		};
		for (let index = 0; index < this.plan.length; index++) {
			const row = this.plan[index];
			if (typeof row === "string") emit(index, row);
			else if ("para" in row) this.paragraph(row, room, index, emit);
			else emit(index, row.text);
		}
		this.cache = { plan: this.plan, pad: this.pad, width, output, hit };
		return output;
	}

	private paragraph(row: Extract<Row, { para: Passage }>, room: number, index: number, emit: (index: number, text: string) => void) {
		const put = (text: string) => emit(index, row.tint(text));
		if (!row.open) return put(`▸ ${row.para.head}`);
		const lines: string[] = [];
		let overflow = false;
		outer: for (const line of row.para.text.split("\n")) {
			for (const part of this.tail.wrapTextWithAnsi(line, Math.max(1, room - 2))) {
				if (lines.length >= LOOP_PASSAGE_ROWS) {
					overflow = true;
					break outer;
				}
				lines.push(part);
			}
		}
		for (let at = 0; at < lines.length; at++) put(at === 0 ? `▾ ${lines[at]}` : `  ${lines[at]}`);
		if (overflow) put("  …");
	}

	handleMouse(event: TuiMouseEvent): { handled: boolean } | undefined {
		if (!this.cache || event.type !== "click" || event.button !== "left") return undefined;
		const row = this.plan[this.cache.hit[event.y]];
		if (!row || typeof row === "string" || !row.act) return undefined;
		row.act();
		return { handled: true };
	}
}

export class PaddedFrame implements Component {
	private cache: { width: number; output: string[]; innerRow: number; followRow: number } | undefined;
	readonly inner: Component;
	private pad: number;
	private lead: Component | undefined;
	private follow: Component | undefined;

	constructor(inner: Component, pad: number, lead?: Component, follow?: Component) {
		this.inner = inner;
		this.pad = pad;
		this.lead = lead;
		this.follow = follow;
	}

	invalidate() {
		this.cache = undefined;
		this.lead?.invalidate();
		this.inner.invalidate();
		this.follow?.invalidate();
	}

	render(width: number): string[] {
		if (this.cache && this.cache.width === width) return this.cache.output;
		const prefix = " ".repeat(this.pad);
		const output: string[] = [];
		if (this.lead) output.push(...this.lead.render(width));
		const innerRow = output.length;
		for (const line of this.inner.render(Math.max(1, width - this.pad))) output.push(prefix + line);
		const followRow = output.length;
		if (this.follow) output.push(...this.follow.render(width));
		this.cache = { width, output, innerRow, followRow };
		return output;
	}

	handleMouse(event: TuiMouseEvent): TuiMouseEventResult | undefined {
		if (!this.cache) return undefined;
		if (this.lead && event.y < this.cache.innerRow) return this.lead.handleMouse?.(event);
		if (this.follow && event.y >= this.cache.followRow) return this.follow.handleMouse?.({ ...event, y: event.y - this.cache.followRow, height: this.cache.output.length - this.cache.followRow });
		return undefined;
	}
}

export function createQuietRenderers(toolName: string, base: ToolRenderers | undefined, tail: Tail, loop?: LoopAccess): ToolRenderers {
	const renderer = (slot: "renderCall" | "renderResult") => (base?.[slot] as ((...args: unknown[]) => Component) | undefined);
	const innerComponent = (last: Component | undefined): Component | undefined => (last instanceof PaddedFrame ? last.inner : last instanceof RenderedRow ? undefined : last);
	const row = (last: Component | undefined) => (last instanceof RenderedRow ? last : new RenderedRow(tail));
	const resultLines = toolName === "codemode" ? codemodeResultLines : foldedResultLines;
	const state = (context: RenderContext, key: string) => ((context.state as Record<string, RenderedRow | undefined>)[key] ??= new RenderedRow(tail));
	const claim = (context: RenderContext): LoopStep | undefined => {
		if (!loop) return undefined;
		const step = loop.log.steps.get(context.toolCallId);
		if (!step) {
			loop.log.orphan(context.toolCallId, context.invalidate);
			return undefined;
		}
		step.invalidate = context.invalidate;
		loop.log.orphans.delete(step.id);
		return step;
	};
	const tint = (theme: Theme) => (text: string) => theme.fg("thinkingText", theme.italic(text));
	const blank = (context: RenderContext) => {
		const target = row(context.lastComponent);
		target.setLines([], context.outputPad);
		return target;
	};
	const headRows = (step: LoopStep, theme: Theme): Row[] => {
		const rows: Row[] = [];
		if (step === loop?.log.firstOwned(step.loop)) rows.push({ text: loopOverview(step.loop, true, loop.now(), theme, loop.log.language()), act: step.loop.flip });
		pushParagraphs(rows, step.above, step.openAbove, (index) => segmentFlip(step, "above", index), tint(theme));
		return rows;
	};
	const tailRows = (step: LoopStep, theme: Theme): Row[] => {
		const rows: Row[] = [];
		pushParagraphs(rows, step.below, step.openBelow, (index) => segmentFlip(step, "below", index), tint(theme));
		return rows;
	};
	return {
		renderShell: "self",
		renderCall(args, theme, context) {
			const step = claim(context);
			const mode = step && loop ? loopMode(loop, step) : "plain";
			if (mode === "hidden") return blank(context);
			if (step && loop && mode === "overview") {
				const target = row(context.lastComponent);
				target.setRows([{ text: loopOverview(step.loop, false, loop.now(), theme, loop.log.language()), act: step.loop.flip }], context.outputPad);
				return target;
			}
			if (context.expanded) {
				const call = renderer("renderCall");
				if (!call) throw new DelegateToDefault("renderCall");
				const inner = call(args, theme, { ...context, lastComponent: innerComponent(context.lastComponent) });
				const head = step && mode === "open" ? headRows(step, theme) : [];
				if (head.length === 0) return inner;
				const lead = state(context, "lead");
				lead.setRows(head, context.outputPad);
				return new PaddedFrame(inner, 0, lead);
			}
			const target = row(context.lastComponent);
			if (step && loop && mode === "open") {
				const rows = headRows(step, theme);
				rows.push(callSummary(toolName, args, theme) + statusSuffix(context, theme));
				target.setRows(rows, context.outputPad);
				return target;
			}
			target.setLines([callSummary(toolName, args, theme) + statusSuffix(context, theme)], context.outputPad);
			return target;
		},
		renderResult(result, options, theme, context) {
			const step = claim(context);
			const mode = step && loop ? loopMode(loop, step) : "plain";
			if (mode === "hidden" || mode === "overview") return blank(context);
			const tail = step && loop && mode === "open" && loop.log.lastOwned(step.loop) === step ? tailRows(step, theme) : [];
			if (options.expanded) {
				const render = renderer("renderResult");
				if (!render) throw new DelegateToDefault("renderResult");
				const inner = render(result, options, theme, { ...context, lastComponent: innerComponent(context.lastComponent) });
				if (tail.length === 0) return new PaddedFrame(inner, context.outputPad);
				const follow = state(context, "follow");
				follow.setRows(tail, context.outputPad);
				return new PaddedFrame(inner, context.outputPad, undefined, follow);
			}
			const lines = resultLines(result, context, theme);
			const target = row(context.lastComponent);
			if (tail.length === 0) target.setLines(lines, context.outputPad);
			else target.setRows([...lines, ...tail], context.outputPad);
			return target;
		},
	};
}

function hidesThinking(pi: { getSettings?: () => { hideThinkingBlock?: unknown } | undefined }): boolean {
	return pi.getSettings?.()?.hideThinkingBlock === true;
}

let armed: { timer: ReturnType<typeof setTimeout>; ticks: number } | undefined;

function armTicker(log: LoopLog) {
	if (armed) return;
	const state = { timer: setTimeout(() => fireTicker(log, state), LOOP_TICK_MS), ticks: 0 };
	armed = state;
}

function fireTicker(log: LoopLog, state: { timer: ReturnType<typeof setTimeout>; ticks: number }) {
	if (armed !== state) return;
	if (!log.running() || ++state.ticks > LOOP_TICK_CAP) {
		armed = undefined;
		return;
	}
	log.lastOwned(log.currentLoop())?.invalidate?.();
	state.timer = setTimeout(() => fireTicker(log, state), LOOP_TICK_MS);
}

function disarmTicker() {
	if (!armed) return;
	clearTimeout(armed.timer);
	armed = undefined;
}

export function wireLoop(pi: Host, clock: () => number = Date.now): LoopAccess {
	const log = new LoopLog(clock);
	log.override(() => pinnedLanguage((pi.getSettings?.() as { quietTui?: { language?: unknown } } | undefined)?.quietTui?.language));
	const loop: LoopAccess = { log, folding: () => hidesThinking(pi), forceOpen: () => liveView()?.getToolsExpanded?.() === true, now: clock };
	const redraw = (loops: readonly Loop[]) => {
		for (const group of loops) log.refresh(group);
	};
	let view: ExtensionUIContext | undefined;
	const liveView = () => {
		try {
			return view;
		} catch {
			return undefined;
		}
	};
	let seen: boolean | undefined;
	let probe: ReturnType<typeof setTimeout> | undefined;
	let unlisten: (() => void) | undefined;
	const syncAfterInput = () => {
		probe ??= setTimeout(() => {
			probe = undefined;
			const now = loop.folding();
			const before = seen;
			seen = now;
			if (before !== undefined && before !== now) log.redraw();
		}, 0);
		return undefined;
	};
	if (typeof pi.on !== "function") return loop;
	pi.on("message_start", (event) => {
		if (event.message.role !== "user") return;
		log.hear(event.message);
		log.refresh(log.breakOff());
	});
	pi.on("message_update", (event) => {
		if (event.message.role === "assistant") redraw(log.calls(event.message));
	});
	pi.on("message_end", (event) => {
		if (event.message.role === "assistant") redraw(log.message(event.message));
	});
	pi.on("tool_execution_start", (event) => {
		if (event.parentToolCallId) return;
		log.refresh(log.started(event.toolCallId, event.toolName));
		armTicker(log);
	});
	pi.on("tool_execution_end", (event) => {
		if (event.parentToolCallId) return;
		log.refresh(log.ended(event.toolCallId, event.isError));
		if (!log.running()) disarmTicker();
	});
	pi.on("agent_end", () => {
		redraw(log.settle());
		disarmTicker();
	});
	pi.on("session_start", (_event, ctx) => {
		disarmTicker();
		view = ctx?.ui;
		unlisten?.();
		unlisten = ctx?.ui?.onTerminalInput?.(syncAfterInput);
		ctx?.ui?.setHiddenThinkingLabel?.("");
		log.rebuild(ctx?.sessionManager?.buildContextEntries?.() ?? []);
		seen = loop.folding();
	});
	pi.on("session_shutdown", () => disarmTicker());
	return loop;
}

export function registerQuiet(pi: Pick<ExtensionAPI, "registerToolRenderer">, tail: Tail, loop: LoopAccess) {
	pi.registerToolRenderer((toolName, next) => {
		const base = next();
		const owned = takesOver(toolName, base);
		loop.log.classify(toolName, owned);
		return owned ? createQuietRenderers(toolName, base, tail, loop) : base;
	});
}

export default async function (pi: ExtensionAPI) {
	const { truncateToWidth, wrapTextWithAnsi } = await import("@earendil-works/pi-tui");
	disarmTicker();
	registerQuiet(pi, { truncateToWidth, wrapTextWithAnsi }, wireLoop(pi));
}
