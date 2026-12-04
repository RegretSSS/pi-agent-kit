import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { closeSync, openSync, readSync } from "node:fs";
import { setFlagsFromString } from "node:v8";
import { runInNewContext } from "node:vm";

export const DEFAULTS = { keepCompactions: 3, minEntries: 3000 } as const;
const STORE: unique symbol = Symbol("pi-agent-kit.session-trim.store");
const ENTRY: unique symbol = Symbol("pi-agent-kit.session-trim.entry");
const LOST: unique symbol = Symbol("pi-agent-kit.session-trim.lost");
const CHILL: Readonly<Record<string, readonly string[]>> = {
	compaction: ["summary", "details", "systemMessage"],
	branch_summary: ["summary", "details"],
	custom: ["data"],
	custom_message: ["content", "details"],
	context_edit: ["replacement"],
};
const FALLBACK: Readonly<Record<string, unknown>> = { content: [], summary: "" };
const KEPT: ReadonlySet<string> = new Set(["role", "usage", "timestamp", "provider", "model", "responseModel", "stopReason", "toolCallId", "isError"]);
const COLD = { none: 0, same: 1, fresh: 2, again: 3 } as const;
const ID_HEAD = /^\{"type":"[^"\\]{1,32}","id":"([^"\\]{1,64})"/;
const ID_TAIL = /,"id":"([^"\\]{1,64})","parentId":(?:"[^"\\]*"|null),"timestamp":"[^"\\]*"\}\s*$/;
const HEAD_BYTES = 128;
const TAIL_BYTES = 256;
const LINE_BYTES = 64 * 1024;
const SCAN_BYTES = 1024 * 1024;
const GIANT_LINE = 16 * 1024 * 1024;
const RESTLESS = 200;
const SETTLE_MS = 2000;
const NOTHING: Buffer = Buffer.alloc(0);

export type TrimEntry = { id: string; parentId: string | null; type: string; customType?: string; firstKeptEntryId?: string };
export type TrimInternal = { fileEntries: TrimEntry[]; byId: Map<string, TrimEntry>; flushed: boolean; sessionFile?: string };
export type TrimSettings = { enabled?: boolean; keepCompactions?: number; minEntries?: number };
export type TrimPolicy = { enabled: boolean; keepCompactions: number; minEntries: number };
export type TrimReport = { total: number; kept: number; cold: number; fresh: number; refrozen: number };
export type TrimHooks = { rearm: () => void; warn: (text: string) => void };
type ColdStore = { file: string | undefined; offsets: Map<string, number> | undefined; stale: boolean; thawed: number; lost: boolean; hooks: TrimHooks | undefined };
type Session = Pick<ExtensionContext, "sessionManager" | "ui">;
type Holder = { [STORE]?: ColdStore; [ENTRY]?: object; [LOST]?: boolean };

const stores = new WeakMap<object, ColdStore>();
const accessors = new Map<string, PropertyDescriptor>();
const getters = new Set<(this: object) => unknown>();
let lineChunk: Buffer | undefined;
let scanChunk: Buffer | undefined;

export function policyOf(settings: TrimSettings | undefined): TrimPolicy {
	const whole = (value: number | undefined, floor: number): value is number => typeof value === "number" && Number.isInteger(value) && value >= floor;
	return {
		enabled: settings?.enabled !== false,
		keepCompactions: whole(settings?.keepCompactions, 1) ? settings.keepCompactions : DEFAULTS.keepCompactions,
		minEntries: whole(settings?.minEntries, 0) ? settings.minEntries : DEFAULTS.minEntries,
	};
}

export function anchorOf(path: readonly TrimEntry[], keep: number): number | undefined {
	const compactions: number[] = [];
	for (let index = 0; index < path.length; index++) if (path[index].type === "compaction") compactions.push(index);
	const chosen = compactions[Math.max(0, compactions.length - Math.max(1, keep))];
	if (chosen === undefined) return undefined;
	const firstKept = path[chosen].firstKeptEntryId;
	const at = firstKept === undefined ? -1 : path.findIndex((entry) => entry.id === firstKept);
	if (at >= 0) return at;
	return chosen === compactions[compactions.length - 1] ? undefined : chosen;
}

export function planOf(path: readonly TrimEntry[], policy: TrimPolicy): number | undefined {
	const anchor = anchorOf(path, policy.keepCompactions);
	return anchor === undefined || anchor <= policy.minEntries ? undefined : anchor;
}

function accessor(field: string): PropertyDescriptor {
	const known = accessors.get(field);
	if (known) return known;
	const get = function (this: object): unknown {
		thaw(this);
		return (this as Record<string, unknown>)[field];
	};
	const set = function (this: object, value: unknown): void {
		thaw(this);
		Object.defineProperty(this, field, { value, writable: true, enumerable: true, configurable: true });
	};
	getters.add(get);
	const made = { get, set, enumerable: true, configurable: true };
	accessors.set(field, made);
	return made;
}

function lineId(line: Buffer): string | undefined {
	const head = ID_HEAD.exec(line.subarray(0, HEAD_BYTES).toString("latin1"));
	if (head) return head[1];
	const tail = ID_TAIL.exec(line.subarray(Math.max(0, line.length - TAIL_BYTES)).toString("latin1"));
	if (tail) return tail[1];
	if (line.length > GIANT_LINE) return undefined;
	try {
		const id = (JSON.parse(line.toString("utf8")) as { id?: unknown } | null)?.id;
		return typeof id === "string" || typeof id === "number" ? String(id) : undefined;
	} catch {
		return undefined;
	}
}

function scan(file: string): Map<string, number> {
	const offsets = new Map<string, number>();
	let fd: number;
	try {
		fd = openSync(file, "r");
	} catch {
		return offsets;
	}
	scanChunk ??= Buffer.allocUnsafe(SCAN_BYTES);
	let carry = NOTHING;
	let base = 0;
	try {
		for (let read = readSync(fd, scanChunk, 0, SCAN_BYTES, null); read > 0; read = readSync(fd, scanChunk, 0, SCAN_BYTES, null)) {
			const data = carry.length === 0 ? scanChunk.subarray(0, read) : Buffer.concat([carry, scanChunk.subarray(0, read)]);
			let from = 0;
			for (let nl = data.indexOf(10); nl >= 0; nl = data.indexOf(10, from)) {
				const id = lineId(data.subarray(from, nl));
				if (id !== undefined) offsets.set(id, base + from);
				from = nl + 1;
			}
			carry = from === data.length ? NOTHING : Buffer.from(data.subarray(from));
			base += from;
		}
	} catch {
		return offsets;
	} finally {
		closeSync(fd);
	}
	return offsets;
}

function readLine(file: string, offset: number): TrimEntry | undefined {
	let fd: number;
	try {
		fd = openSync(file, "r");
	} catch {
		return undefined;
	}
	lineChunk ??= Buffer.allocUnsafe(LINE_BYTES);
	const parts: Buffer[] = [];
	let at = offset;
	try {
		for (let read = readSync(fd, lineChunk, 0, LINE_BYTES, at); read > 0; read = readSync(fd, lineChunk, 0, LINE_BYTES, at)) {
			const nl = lineChunk.subarray(0, read).indexOf(10);
			if (nl >= 0 || read < LINE_BYTES) {
				parts.push(lineChunk.subarray(0, nl >= 0 ? nl : read));
				break;
			}
			parts.push(Buffer.from(lineChunk.subarray(0, read)));
			at += read;
		}
	} catch {
		return undefined;
	} finally {
		closeSync(fd);
	}
	if (parts.length === 0) return undefined;
	try {
		return JSON.parse((parts.length === 1 ? parts[0] : Buffer.concat(parts)).toString("utf8")) as TrimEntry;
	} catch {
		return undefined;
	}
}

function readBack(store: ColdStore, entry: TrimEntry): TrimEntry | undefined {
	if (store.file === undefined) return undefined;
	try {
		store.offsets ??= scan(store.file);
		const offset = store.offsets.get(entry.id);
		if (offset === undefined) return undefined;
		const real = readLine(store.file, offset);
		if (real?.id === entry.id) {
			store.stale = false;
			return real;
		}
		if (store.stale) return undefined;
		store.offsets = scan(store.file);
		const again = store.offsets.get(entry.id);
		if (again === undefined || again === offset) {
			store.stale = true;
			return undefined;
		}
		const retry = readLine(store.file, again);
		if (retry?.id !== entry.id) {
			store.stale = true;
			return undefined;
		}
		return retry;
	} catch {
		return undefined;
	}
}

function refill(target: object, source: unknown): void {
	const record = source as Record<string, unknown> | null | undefined;
	for (const key of Object.keys(target)) {
		const descriptor = Object.getOwnPropertyDescriptor(target, key);
		if (!descriptor?.get || !getters.has(descriptor.get as (this: object) => unknown)) continue;
		if (record && !(key in record) && !(key in FALLBACK)) {
			delete (target as Record<string, unknown>)[key];
			continue;
		}
		Object.defineProperty(target, key, { value: record && key in record ? record[key] : FALLBACK[key], writable: true, enumerable: true, configurable: true });
	}
}

function lost(store: ColdStore, entry: TrimEntry): void {
	if (store.lost) return;
	store.lost = true;
	store.hooks?.warn(`会话历史里有条目(「${entry.id}」)的正文从会话文件里读不回来,它只剩骨架`);
}

function thaw(holder: object): void {
	const owner = (holder as Holder)[ENTRY] ?? holder;
	const store = (owner as Holder)[STORE];
	if (!store) return;
	const entry = owner as TrimEntry;
	const real = readBack(store, entry);
	refill(owner, real);
	const message = (owner as { message?: unknown }).message;
	if (typeof message === "object" && message !== null && (message as Holder)[ENTRY] === owner) refill(message, (real as { message?: object } | undefined)?.message);
	if (real === undefined) {
		lost(store, entry);
		Object.defineProperty(owner, LOST, { value: true, configurable: true });
		return;
	}
	store.thawed++;
	if (store.thawed >= RESTLESS) store.hooks?.rearm();
}

function frozen(source: object, cold: readonly string[]): boolean {
	return cold.every((key) => {
		const descriptor = Object.getOwnPropertyDescriptor(source, key);
		return descriptor === undefined || (descriptor.get !== undefined && getters.has(descriptor.get as (this: object) => unknown));
	});
}

function carve(source: Record<string, unknown>, cold: readonly string[]): Record<string, unknown> {
	const shell: Record<string, unknown> = {};
	for (const key of Object.keys(source)) if (!cold.includes(key)) shell[key] = source[key];
	for (const key of cold) if (key in source) Object.defineProperty(shell, key, accessor(key));
	return shell;
}

function chill(store: ColdStore, manager: TrimInternal, index: number): number {
	const entry = manager.fileEntries[index];
	const seen = (entry as Holder)[STORE] !== undefined;
	if (seen && (entry as Holder)[LOST]) return COLD.same;
	const message = (entry as { message?: unknown }).message;
	if (entry.type === "message" && typeof message === "object" && message !== null) {
		const source = message as Record<string, unknown>;
		const cold = Object.keys(source).filter((key) => !KEPT.has(key));
		if (cold.length === 0 || frozen(source, cold)) return cold.length === 0 ? COLD.none : COLD.same;
		const shell = carve(source, cold);
		Object.defineProperty(shell, ENTRY, { value: entry, writable: true, configurable: true });
		(entry as { message?: unknown }).message = shell;
		Object.defineProperty(entry, STORE, { value: store, writable: true, configurable: true });
		return seen ? COLD.again : COLD.fresh;
	}
	const cold = CHILL[entry.type];
	if (!cold || cold.every((key) => !(key in entry))) return COLD.none;
	const source = entry as unknown as Record<string, unknown>;
	if (frozen(source, cold)) return COLD.same;
	const shell = carve(source, cold) as TrimEntry;
	Object.defineProperty(shell, STORE, { value: store, writable: true, configurable: true });
	manager.fileEntries[index] = shell;
	manager.byId.set(entry.id, shell);
	return seen ? COLD.again : COLD.fresh;
}

function storeOf(manager: TrimInternal, hooks: TrimHooks | undefined): ColdStore {
	let store = stores.get(manager);
	if (!store || store.file !== manager.sessionFile) {
		store = { file: manager.sessionFile, offsets: undefined, stale: false, thawed: 0, lost: false, hooks };
		stores.set(manager, store);
	}
	store.hooks = hooks;
	return store;
}

export function applyTrim(manager: TrimInternal, path: readonly TrimEntry[], start: number, hooks?: TrimHooks): TrimReport {
	const store = storeOf(manager, hooks);
	const window = new Set(path.slice(start).map((entry) => entry.id));
	const report: TrimReport = { total: manager.fileEntries.length - 1, kept: window.size, cold: 0, fresh: 0, refrozen: 0 };
	for (let index = 0; index < manager.fileEntries.length; index++) {
		const entry = manager.fileEntries[index];
		if (entry.type === "session" || window.has(entry.id)) continue;
		const state = chill(store, manager, index);
		if (state !== COLD.none) report.cold++;
		if (state === COLD.fresh) report.fresh++;
		else if (state === COLD.again) report.refrozen++;
	}
	store.thawed = 0;
	return report;
}

export function collect(): void {
	const exposed = (globalThis as { gc?: () => void }).gc;
	if (typeof exposed === "function") return exposed();
	try {
		setFlagsFromString("--expose_gc");
		runInNewContext("gc()");
	} catch {}
}

export function trimSession(pi: Pick<ExtensionAPI, "getSettings">, ctx: Session, hooks?: TrimHooks): TrimReport | undefined {
	const policy = policyOf((pi.getSettings?.() as { sessionTrim?: TrimSettings } | undefined)?.sessionTrim);
	if (!policy.enabled) return undefined;
	const manager = ctx.sessionManager as unknown as TrimInternal | undefined;
	if (!manager || !Array.isArray(manager.fileEntries) || !(manager.byId instanceof Map) || manager.flushed !== true) return undefined;
	const path = ctx.sessionManager.getBranch() as readonly TrimEntry[];
	const anchor = planOf(path, policy);
	if (anchor === undefined) return undefined;
	const report = applyTrim(manager, path, anchor, hooks);
	if (report.fresh + report.refrozen > 0) collect();
	if (report.fresh > 0) ctx.ui?.notify?.(`会话历史已裁剪:共 ${report.total} 条,窗口外 ${report.cold} 条只留骨架(留最近 ${policy.keepCompactions} 次压缩;文件没动)`, "info");
	return report;
}

export default function (pi: ExtensionAPI) {
	let live = true;
	let view: Session | undefined;
	let timer: ReturnType<typeof setTimeout> | undefined;
	const hooks: TrimHooks = {
		rearm: () => schedule(SETTLE_MS),
		warn: (text) => {
			if (live) view?.ui?.notify?.(text, "warning");
		},
	};
	const schedule = (delay: number) => {
		if (!live) return;
		clearTimeout(timer);
		timer = setTimeout(() => {
			if (!live || !view?.sessionManager) return;
			try {
				trimSession(pi, view, hooks);
			} catch {}
		}, delay);
	};
	const later = (ctx: Session | undefined) => {
		if (!ctx?.sessionManager) return;
		view = ctx;
		schedule(0);
	};
	pi.on("session_start", (_event, ctx) => later(ctx));
	pi.on("session_compact", (event, ctx) => {
		if (!event.willRetry) later(ctx);
	});
	pi.on("session_tree", (_event, ctx) => later(ctx));
	pi.on("session_shutdown", () => {
		live = false;
		clearTimeout(timer);
	});
}
