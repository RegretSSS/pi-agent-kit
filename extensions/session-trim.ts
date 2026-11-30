import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { setFlagsFromString } from "node:v8";
import { runInNewContext } from "node:vm";

export const TRIM_HOOK: unique symbol = Symbol.for("pi-agent-kit.session-trim");
export const DEFAULTS = { keepCompactions: 3, minEntries: 3000 } as const;
const SINGLES = new Set(["session_info", "thinking_level_change", "model_change"]);
const RECORDS = new Set(["subagents:record"]);

export type TrimEntry = { id: string; parentId: string | null; type: string; customType?: string; firstKeptEntryId?: string };
export type TrimInternal = { fileEntries: TrimEntry[]; byId: Map<string, TrimEntry>; flushed: boolean };
export type TrimSettings = { enabled?: boolean; keepCompactions?: number; minEntries?: number };
export type TrimPolicy = { enabled: boolean; keepCompactions: number; minEntries: number };
export type EntryWriter = (customType: string, data: unknown) => void;
export type Checkpoint = (append: EntryWriter, path: readonly TrimEntry[], window: readonly TrimEntry[]) => void | Promise<void>;
export type TrimReport = { dropped: number; kept: number };
type Host = typeof globalThis & { [TRIM_HOOK]?: Map<string, Checkpoint> };
type Session = Pick<ExtensionContext, "sessionManager" | "ui">;

const checkpoints = (): Map<string, Checkpoint> => {
	const host = globalThis as Host;
	if (!(host[TRIM_HOOK] instanceof Map)) host[TRIM_HOOK] = new Map<string, Checkpoint>();
	return host[TRIM_HOOK];
};

export function beforeSessionTrim(name: string, checkpoint: Checkpoint): void {
	checkpoints().set(name, checkpoint);
}

export function cancelSessionTrim(name: string): void {
	checkpoints().delete(name);
}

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

export function leadOf(path: readonly TrimEntry[], anchor: number): TrimEntry[] {
	const picked: { entry: TrimEntry; index: number }[] = [];
	const last = new Map<string, number>();
	for (let index = 0; index < anchor; index++) {
		const entry = path[index];
		if (SINGLES.has(entry.type)) last.set(entry.type, index);
		else if (entry.type === "custom" && RECORDS.has(String(entry.customType))) picked.push({ entry, index });
	}
	for (const [type, index] of last) picked.push({ entry: path[index], index });
	return picked.sort((one, two) => one.index - two.index).map((item) => item.entry);
}

export function planOf(path: readonly TrimEntry[], policy: TrimPolicy): number | undefined {
	const anchor = anchorOf(path, policy.keepCompactions);
	if (anchor === undefined || anchor - leadOf(path, anchor).length <= policy.minEntries) return undefined;
	return anchor;
}

export function applyTrim(manager: TrimInternal, path: readonly TrimEntry[], start: number): TrimReport {
	const chain = [...leadOf(path, start), ...path.slice(start)];
	for (let index = 1; index < chain.length; index++) chain[index].parentId = chain[index - 1].id;
	chain[0].parentId = null;
	manager.fileEntries = [...manager.fileEntries.filter((entry) => entry.type === "session"), ...chain];
	manager.byId = new Map(chain.map((entry) => [entry.id, entry] as const));
	return { dropped: path.length - chain.length, kept: chain.length };
}

export function collect(): void {
	const exposed = (globalThis as { gc?: () => void }).gc;
	if (typeof exposed === "function") return exposed();
	try {
		setFlagsFromString("--expose_gc");
		runInNewContext("gc()");
	} catch {}
}

export async function trimSession(pi: Pick<ExtensionAPI, "getSettings" | "appendEntry">, ctx: Session): Promise<TrimReport | undefined> {
	const policy = policyOf((pi.getSettings?.() as { sessionTrim?: TrimSettings } | undefined)?.sessionTrim);
	if (!policy.enabled) return undefined;
	const manager = ctx.sessionManager as unknown as TrimInternal | undefined;
	if (!manager || !Array.isArray(manager.fileEntries) || !(manager.byId instanceof Map) || manager.flushed !== true) return undefined;
	const path = ctx.sessionManager.getBranch() as readonly TrimEntry[];
	const anchor = planOf(path, policy);
	if (anchor === undefined) return undefined;
	for (const [name, checkpoint] of checkpoints()) {
		try {
			await checkpoint((customType, data) => pi.appendEntry(customType, data), path, path.slice(anchor));
		} catch (error) {
			ctx.ui?.notify?.(`会话没裁:「${name}」的检查点失败了(${error instanceof Error ? error.message : String(error)}),历史原样留在内存里`, "warning");
			return undefined;
		}
	}
	const live = ctx.sessionManager.getBranch() as readonly TrimEntry[];
	if (live.length < path.length || live[anchor]?.id !== path[anchor]?.id || live[path.length - 1]?.id !== path[path.length - 1]?.id) return undefined;
	const report = applyTrim(manager, live, anchor);
	collect();
	ctx.ui?.notify?.(`会话历史已裁剪:内存里 ${live.length} 条留 ${report.kept} 条(留最近 ${policy.keepCompactions} 次压缩;文件没动)`, "info");
	return report;
}

export default function (pi: ExtensionAPI) {
	pi.on("session_start", (_event, ctx) => {
		if (!ctx?.sessionManager) return;
		setTimeout(() => void trimSession(pi, ctx), 0);
	});
}
