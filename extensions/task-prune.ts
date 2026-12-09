import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

export const LEDGER_ENTRY = "task-prune";
export const RETENTION_ENTRY = "task-prune.retention";
export const TODO_OP_ENTRY = "todo-op";
export const DEFAULTS = { minNetTokens: 30000, historyKeep: 10, idleTurns: 0, peakBudgetTokens: 300000, peakBudgetRatio: 0.5, exploreTokens: 65000, writeTokens: 20000 } as const;
export const PLACEHOLDER = "[任务级剪裁:此工具结果属于已完成任务的过程,已省略;结论见任务边界保留段]";
export const RETENTION_HEAD = "[任务边界保留段]";
export const DISCLOSURE_CHARS = 120;
export const RETENTION_NOTE = "以下已完成任务的工作过程已从模型视图里确定性剪除(不调模型);原始条目仍在会话文件里。在此基础上继续,不要重做;需要细节时读相关文件,或按「原始区间」里的完成调用回看。";
const PRESENT: unique symbol = Symbol.for("pi-agent-kit.task-prune.present");
type PresenceHolder = typeof globalThis & { [PRESENT]?: Set<object> };
const BASH_WRITES: readonly RegExp[] = [/(?<![=-])>{1,2}\s*(?!\/dev\/null|&)\S/, /<<-?\s*['"]?[A-Za-z_]/, /\btee\s+(?:-a\s+)?\S/, /\b(?:sed|perl)\s+(?:-\S+\s+)*-i/, /\bpython3?\s+-c\b/, /\bnode\s+-e\b/, /\bawk\s+(?:-\S+\s+)*-i\b/];

export type TodoType = "explore" | "write";
export type TodoStatus = "pending" | "in_progress" | "done";
export type Trigger = "in_progress" | "add" | "idle";
type ContentItem = { type?: string; text?: string; thinking?: string; id?: string; name?: string; arguments?: unknown };
type Message = { role?: string; content?: unknown; toolCallId?: string; toolName?: string };
export type BranchEntry = { id: string; type: string; customType?: string; message?: Message; content?: unknown; data?: unknown; details?: unknown; firstKeptEntryId?: string };
export type PruneSettings = { enabled?: boolean; minNetTokens?: number; historyKeep?: number; requirePressure?: boolean; peakBudgetTokens?: number | null; idleTurns?: number; productiveTools?: string[]; bashWritePatterns?: string[] };
export type PrunePolicy = { enabled: boolean; minNetTokens: number; historyKeep: number; requirePressure: boolean; peakBudgetTokens: number | null; idleTurns: number; productive: ReadonlySet<string>; bashWrites: readonly RegExp[] };
export type TodoOp = { op: "add"; id: number; text: string; type?: TodoType } | { op: "status"; id: number; status: TodoStatus; callId?: string; completion?: string } | { op: "archive"; ids: number[] } | { op: "clear" };
export type Candidate = { key: string; id: number; text: string; type: TodoType; completion: string; anchorCallId: string; doneCallId: string; anchorOp: number; era: number };
export type Change = { path: string; plus: number; minus: number; version: number };
export type TaskRecord = { key: string; id: number; text: string; type: TodoType; completion: string; anchorCallId: string; doneCallId: string; startId: string; endId: string; changes: Change[] };
export type CommittedRecord = { kind: "committed"; trigger: Trigger; tasks: TaskRecord[]; omitted: string[]; replaced: string[]; disclosed: number; netTokens: number; chains: number };
export type Verdict = { id: number; key: string; verdict: "pruned" | "deferred" | "invalid"; reason?: string; netTokens?: number };
export type EvaluationRecord = { kind: "evaluation"; trigger: Trigger; waterTokens: number | null; minNetTokens: number; verdicts: Verdict[] };
export type Ledger = {
	tasks: Map<number, Tracked>;
	candidates: Candidate[];
	committed: CommittedRecord[];
	evaluations: EvaluationRecord[];
	anchors: { id: number; callId: string; op: number; era: number }[];
	retentionIds: string[];
	omitted: Set<string>;
	replaced: Set<string>;
	horizon: number;
	folded: number;
	leafId: string | null;
	era: number;
	idleTurns: number;
	sawTrigger: Trigger | null;
	pending: EvaluationRecord | null;
	fresh: boolean;
};
type Region = { id: number; from: number; to: number };
type Tracked = { id: number; text: string; type: TodoType; open: boolean; started: boolean; anchorCallId?: string; anchorOp: number; earliestCallId?: string; status: TodoStatus; era: number };
type Index = { calls: Map<string, number>; results: Map<string, number>; order: Map<number, string[]> };
type Placed = { candidate: Candidate; start: number; end: number };
type Plan = { members: Placed[]; start: number; end: number; tasks: TaskRecord[]; omit: number[]; replace: number[]; disclosed: string[]; gross: number; net: number; blocked: string | null };
type Draft = { type: "context_edit"; targetId: string; replacement: { content: { type: "text"; text: string }[] } | null } | { type: "custom"; customType: string; data?: unknown } | { type: "custom_message"; customType: string; content: string; display: boolean; details?: unknown };
export type Evaluation = { record: CommittedRecord | null; verdicts: Verdict[]; text: string };

export function policyOf(settings: PruneSettings | undefined, contextWindow?: number): PrunePolicy {
	const whole = (value: number | null | undefined, floor: number): number | null => (typeof value === "number" && Number.isInteger(value) && value >= floor ? value : null);
	const budget = contextWindow && contextWindow > 0 ? contextWindow * DEFAULTS.peakBudgetRatio : DEFAULTS.peakBudgetTokens;
	return {
		enabled: settings?.enabled !== false,
		minNetTokens: whole(settings?.minNetTokens, 0) ?? DEFAULTS.minNetTokens,
		historyKeep: whole(settings?.historyKeep, 1) ?? DEFAULTS.historyKeep,
		requirePressure: settings?.requirePressure === true,
		peakBudgetTokens: settings?.peakBudgetTokens === null ? null : whole(settings?.peakBudgetTokens, 1) ?? Math.min(Math.round(budget), DEFAULTS.peakBudgetTokens),
		idleTurns: whole(settings?.idleTurns, 0) ?? DEFAULTS.idleTurns,
		productive: new Set(settings?.productiveTools ?? ["write", "edit"]),
		bashWrites: settings?.bashWritePatterns ? settings.bashWritePatterns.flatMap((source) => compiled(source)) : BASH_WRITES,
	};
}

function compiled(source: string): RegExp[] {
	try {
		return [new RegExp(source)];
	} catch {
		return [];
	}
}

export function publishPresence(token: object, present: boolean): void {
	const holders = ((globalThis as PresenceHolder)[PRESENT] ??= new Set());
	if (present) holders.add(token);
	else holders.delete(token);
}

export function emptyLedger(): Ledger {
	return { tasks: new Map(), candidates: [], committed: [], evaluations: [], anchors: [], retentionIds: [], omitted: new Set(), replaced: new Set(), horizon: 0, folded: 0, leafId: null, era: 0, idleTurns: 0, sawTrigger: null, pending: null, fresh: false };
}

export function parseTodoOp(data: unknown): TodoOp | null {
	if (data === null || typeof data !== "object") return null;
	const { op, id, text, type, status, callId, completion, ids } = data as Record<string, unknown>;
	if (op === "add" && typeof id === "number" && typeof text === "string") return { op, id, text, ...(type === "explore" || type === "write" ? { type } : {}) };
	if (op === "status" && typeof id === "number" && (status === "pending" || status === "in_progress" || status === "done")) {
		return { op, id, status, ...(typeof callId === "string" ? { callId } : {}), ...(typeof completion === "string" ? { completion } : {}) };
	}
	if (op === "archive" && Array.isArray(ids)) return { op, ids: ids.filter((item): item is number => typeof item === "number") };
	if (op === "clear") return { op };
	return null;
}

function keptFrom(branch: BranchEntry[], index: number, keptId: string | undefined): number {
	const at = branch.findLastIndex((entry) => entry.id === keptId);
	return at >= 0 && at < index ? at : index + 1;
}

export function foldLedger(ledger: Ledger, branch: BranchEntry[], from: number): Ledger {
	for (let index = from; index < branch.length; index++) {
		const entry = branch[index];
		if (entry.type === "compaction") ledger.horizon = keptFrom(branch, index, entry.firstKeptEntryId);
		else if (entry.type === "message") {
			if (entry.message?.role === "user") ledger.idleTurns = 0;
		} else if (entry.type === "custom_message") {
			if (entry.customType === RETENTION_ENTRY) absorbCommitted(ledger, entry);
		} else if (entry.type === "custom") {
			if (entry.customType === TODO_OP_ENTRY) applyTodoOp(ledger, entry, index);
			else if (entry.customType === LEDGER_ENTRY) absorbEvaluation(ledger, entry);
		}
	}
	ledger.folded = branch.length;
	ledger.leafId = branch.length ? branch[branch.length - 1].id : null;
	return ledger;
}

function applyTodoOp(ledger: Ledger, entry: BranchEntry, index: number): void {
	const op = parseTodoOp(entry.data);
	if (!op) return;
	if (op.op === "add") {
		ledger.tasks.set(op.id, { id: op.id, text: op.text, type: op.type ?? "explore", open: false, started: false, anchorOp: index, status: "pending", era: ledger.era });
		ledger.sawTrigger = ledger.sawTrigger === "in_progress" ? "in_progress" : "add";
		return;
	}
	if (op.op === "archive") {
		for (const id of op.ids) ledger.tasks.delete(id);
		return;
	}
	if (op.op === "clear") {
		ledger.tasks.clear();
		ledger.era += 1;
		return;
	}
	const task = ledger.tasks.get(op.id);
	if (!task) return;
	if (op.status === "in_progress") {
		if (task.started) {
			if (task.open) task.earliestCallId ??= task.anchorCallId;
			else {
				const stale = ledger.candidates.findIndex((item) => item.id === op.id && item.era === task.era);
				if (stale >= 0) {
					task.earliestCallId = ledger.candidates[stale].anchorCallId;
					ledger.candidates.splice(stale, 1);
				} else task.earliestCallId = undefined;
			}
		} else task.earliestCallId = undefined;
		task.anchorCallId = op.callId;
		task.anchorOp = index;
		task.open = true;
		task.started = true;
		task.status = "in_progress";
		for (const [otherId, other] of ledger.tasks) {
			if (otherId !== op.id && other.status === "in_progress") other.status = "pending";
		}
		if (op.callId) ledger.anchors.push({ id: op.id, callId: op.callId, op: index, era: task.era });
		ledger.sawTrigger = "in_progress";
		return;
	}
	if (op.status === "done") {
		if (task.open && task.anchorCallId && op.callId) {
			ledger.fresh = true;
			ledger.candidates.push({ key: entry.id, id: op.id, text: task.text, type: task.type, completion: op.completion ?? "", anchorCallId: task.earliestCallId ?? task.anchorCallId, doneCallId: op.callId, anchorOp: task.anchorOp, era: task.era });
		}
		task.open = false;
		task.status = "done";
		task.earliestCallId = undefined;
		return;
	}
	task.status = "pending";
}

function absorbCommitted(ledger: Ledger, entry: BranchEntry): void {
	ledger.retentionIds.push(entry.id);
	const record = entry.details as Partial<CommittedRecord> | undefined;
	if (record?.kind !== "committed" || !Array.isArray(record.tasks)) return;
	const committed = record as CommittedRecord;
	ledger.committed.push(committed);
	const keys = new Set(committed.tasks.map((task) => task.key));
	ledger.candidates = ledger.candidates.filter((item) => !keys.has(item.key));
	for (const id of committed.omitted ?? []) ledger.omitted.add(id);
	for (const id of committed.replaced ?? []) ledger.replaced.add(id);
}

function absorbEvaluation(ledger: Ledger, entry: BranchEntry): void {
	const record = entry.data as Partial<EvaluationRecord> | undefined;
	if (record?.kind === "evaluation" && Array.isArray(record.verdicts) && entry.data !== ledger.pending) ledger.evaluations.push(record as EvaluationRecord);
	ledger.pending = null;
}

export function indexBranch(branch: BranchEntry[], from = 0): Index {
	const calls = new Map<string, number>();
	const results = new Map<string, number>();
	const order = new Map<number, string[]>();
	for (let index = from; index < branch.length; index++) {
		if (branch[index].type !== "message") continue;
		const message = branch[index].message;
		if (!message) continue;
		if (message.role === "assistant" && Array.isArray(message.content)) {
			const ids: string[] = [];
			for (const item of message.content as ContentItem[]) {
				if (item?.type === "toolCall" && typeof item.id === "string") {
					calls.set(item.id, index);
					ids.push(item.id);
				}
			}
			if (ids.length) order.set(index, ids);
		} else if (message.role === "toolResult" && typeof message.toolCallId === "string") results.set(message.toolCallId, index);
	}
	return { calls, results, order };
}

export function estimateTokens(text: string): number {
	let wide = 0;
	let narrow = 0;
	for (let index = 0; index < text.length; index++) {
		const code = text.charCodeAt(index);
		if (code < 0x80) narrow += 1;
		else if (code < 0xdc00 || code > 0xdfff) wide += 1;
	}
	return wide + Math.ceil(narrow / 4);
}

function contentText(content: unknown): string {
	if (typeof content === "string") return content;
	if (!Array.isArray(content)) return "";
	let text = "";
	for (const item of content as ContentItem[]) {
		if (typeof item?.text === "string") text += item.text;
		else if (typeof item?.thinking === "string") text += item.thinking;
		else if (item?.type === "toolCall") text += JSON.stringify(item.arguments ?? null);
	}
	return text;
}

export function estimateEntry(entry: BranchEntry): number {
	if (entry.type === "custom_message") return estimateTokens(contentText(entry.content));
	if (entry.type !== "message" || !entry.message) return 0;
	return estimateTokens(contentText(entry.message.content));
}

function callItem(entry: BranchEntry, callId: string): ContentItem | undefined {
	if (entry.type !== "message" || !entry.message || !Array.isArray(entry.message.content)) return undefined;
	return (entry.message.content as ContentItem[]).find((item) => item?.type === "toolCall" && item.id === callId);
}

function callName(entry: BranchEntry, callId: string): string {
	return callItem(entry, callId)?.name ?? "";
}

function isProductive(entry: BranchEntry, callId: string, policy: PrunePolicy): boolean {
	const item = callItem(entry, callId);
	if (!item) return false;
	if (policy.productive.has(item.name ?? "")) return true;
	if (item.name !== "bash") return false;
	const command = (item.arguments as { command?: unknown } | undefined)?.command;
	return typeof command === "string" && policy.bashWrites.some((pattern) => pattern.test(command));
}

export function placeCandidate(branch: BranchEntry[], index: Index, candidate: Candidate, horizon: number): { start: number; end: number } | null {
	const done = index.results.get(candidate.doneCallId);
	if (done === undefined) return null;
	const start = index.calls.get(candidate.anchorCallId) ?? horizon;
	let end = done;
	const hinge = index.calls.get(candidate.doneCallId);
	const ids = hinge === undefined ? undefined : index.order.get(hinge);
	if (hinge !== undefined && ids) {
		const at = ids.indexOf(candidate.doneCallId);
		const trailing = ids.slice(at + 1);
		if (trailing.length && trailing.every((id) => callName(branch[hinge], id) === "todo" && index.results.has(id))) {
			for (const id of trailing) end = Math.max(end, index.results.get(id) ?? end);
		}
	}
	return { start, end };
}

export function unfinishedRegions(branch: BranchEntry[], index: Index, ledger: Ledger): Region[] {
	const regions: Region[] = [];
	for (const task of ledger.tasks.values()) {
		if (task.status === "done" || !task.started) continue;
		const later = ledger.anchors.find((anchor) => anchor.op > task.anchorOp);
		const laterMessage = later ? index.calls.get(later.callId) : undefined;
		const to = later ? (laterMessage ?? later.op) : branch.length;
		if (to <= task.anchorOp) continue;
		const origin = task.earliestCallId ?? task.anchorCallId;
		const message = origin ? index.calls.get(origin) : undefined;
		let from = task.anchorOp;
		if (message !== undefined) {
			from = message + 1;
			for (const id of index.order.get(message) ?? []) {
				const result = index.results.get(id);
				if (result !== undefined) from = Math.max(from, result + 1);
			}
		}
		regions.push({ id: task.id, from, to });
	}
	return regions;
}

const NO_CHANGES: Change[] = [];

function lineCount(text: unknown): number {
	return typeof text !== "string" || text === "" ? 0 : text.split("\n").length - (text.endsWith("\n") ? 1 : 0);
}

export function changesOf(branch: BranchEntry[], index: Index, from: number, to: number): Change[] {
	const changes = new Map<string, Change>();
	for (let position = from; position <= to; position++) {
		const entry = branch[position];
		if (entry.type !== "message" || entry.message?.role !== "assistant") continue;
		for (const id of index.order.get(position) ?? []) {
			const item = callItem(entry, id);
			const args = item?.arguments as { path?: unknown; content?: unknown; oldText?: unknown; newText?: unknown } | undefined;
			if (typeof args?.path !== "string") continue;
			if (item?.name === "write" && typeof args.content === "string") bump(changes, args.path, lineCount(args.content), 0);
			else if (item?.name === "edit") bump(changes, args.path, lineCount(args.newText), lineCount(args.oldText));
		}
	}
	return changes.size ? [...changes.values()] : NO_CHANGES;
}

function bump(changes: Map<string, Change>, path: string, plus: number, minus: number): void {
	const known = changes.get(path);
	if (known) {
		known.plus += plus;
		known.minus += minus;
		known.version += 1;
	} else changes.set(path, { path, plus, minus, version: 1 });
}

export function planSpan(branch: BranchEntry[], index: Index, ledger: Ledger, policy: PrunePolicy, members: Placed[], rawStart: number, rawEnd: number): Plan {
	const start = Math.max(rawStart, ledger.horizon);
	const end = rawEnd;
	const omit: number[] = [];
	const replace: number[] = [];
	const disclosed: string[] = [];
	let gross = 0;
	const placeholder = estimateTokens(PLACEHOLDER);
	const inside = (position: number | undefined): position is number => position !== undefined && position >= start && position <= end;
	for (let position = start; position <= end; position++) {
		const entry = branch[position];
		if (entry.type === "custom_message") {
			if (entry.customType === RETENTION_ENTRY || ledger.omitted.has(entry.id)) continue;
			omit.push(position);
			gross += estimateEntry(entry);
			disclosed.push(disclosureLine(entry));
			continue;
		}
		if (entry.type !== "message") continue;
		const role = entry.message?.role;
		if (role === "assistant") {
			if (ledger.omitted.has(entry.id)) continue;
			const ids = index.order.get(position) ?? [];
			const results = ids.map((id) => index.results.get(id));
			const whole = ids.length > 0 && results.every(inside);
			const productive = ids.some((id) => isProductive(entry, id, policy));
			if (!productive && whole) {
				omit.push(position);
				gross += estimateEntry(entry);
				for (const result of results) {
					if (result === undefined || ledger.omitted.has(branch[result].id)) continue;
					omit.push(result);
					gross += estimateEntry(branch[result]);
				}
			} else {
				for (const [at, id] of ids.entries()) {
					const result = results[at];
					if (!inside(result) || isProductive(entry, id, policy) || ledger.replaced.has(branch[result].id)) continue;
					replace.push(result);
					gross += estimateEntry(branch[result]) - placeholder;
				}
			}
			continue;
		}
		if (role === "toolResult") {
			const owner = index.calls.get(entry.message?.toolCallId ?? "");
			if (owner === undefined || inside(owner) || isProductive(branch[owner], entry.message?.toolCallId ?? "", policy) || ledger.replaced.has(entry.id)) continue;
			replace.push(position);
			gross += estimateEntry(entry) - placeholder;
		}
	}
	const tasks = members.map((member) => taskRecord(branch, index, member, ledger.horizon));
	let increment = 0;
	for (const task of tasks) increment += estimateTokens(retentionText([task], [], 1));
	if (disclosed.length) increment += estimateTokens(disclosureLines(disclosed).join("\n"));
	const clash = unfinishedRegions(branch, index, ledger).find(({ from, to }) => from <= end && to > start);
	return { members, start, end, tasks, omit, replace, disclosed, gross, net: gross - increment, blocked: clash ? `区间含未完成任务 #${clash.id} 的足迹` : pairingOk(branch, index, ledger, omit, replace) ? null : "配对不平" };
}

function taskRecord(branch: BranchEntry[], index: Index, member: Placed, horizon: number): TaskRecord {
	const { candidate } = member;
	const start = Math.max(member.start, horizon);
	return { key: candidate.key, id: candidate.id, text: candidate.text, type: candidate.type, completion: candidate.completion, anchorCallId: candidate.anchorCallId, doneCallId: candidate.doneCallId, startId: branch[start].id, endId: branch[member.end].id, changes: changesOf(branch, index, start, member.end) };
}

export function pairingOk(branch: BranchEntry[], index: Index, ledger: Ledger, omit: number[], replace: number[]): boolean {
	const gone = new Set(omit);
	const dropped = (position: number | undefined): boolean => position !== undefined && (gone.has(position) || ledger.omitted.has(branch[position].id));
	for (const position of omit) {
		const message = branch[position].message;
		if (branch[position].type !== "message" || !message) continue;
		if (message.role === "assistant") {
			for (const id of index.order.get(position) ?? []) if (!dropped(index.results.get(id))) return false;
		} else if (message.role === "toolResult" && !dropped(index.calls.get(message.toolCallId ?? ""))) return false;
	}
	for (const position of replace) {
		if (dropped(index.calls.get(branch[position].message?.toolCallId ?? ""))) return false;
	}
	return true;
}

export function evaluate(branch: BranchEntry[], ledger: Ledger, policy: PrunePolicy, trigger: Trigger, waterTokens: number | null): Evaluation {
	const index = indexBranch(branch, ledger.horizon);
	const verdicts: Verdict[] = [];
	const live: Placed[] = [];
	for (const candidate of ledger.candidates) {
		const placed = placeCandidate(branch, index, candidate, ledger.horizon);
		if (!placed) verdicts.push({ id: candidate.id, key: candidate.key, verdict: "invalid", reason: "完成结果已被会话压缩摘要掉" });
		else live.push({ candidate, start: placed.start, end: placed.end });
	}
	ledger.candidates = live.map((member) => member.candidate);
	live.sort((a, b) => a.start - b.start || a.end - b.end);
	const groups: Placed[][] = [];
	for (const member of live) {
		const last = groups[groups.length - 1];
		if (last && member.start <= Math.max(...last.map((item) => item.end)) + 1) last.push(member);
		else groups.push([member]);
	}
	const regions = unfinishedRegions(branch, index, ledger);
	const tasks: TaskRecord[] = [];
	const omit: number[] = [];
	const replace: number[] = [];
	const disclosed: string[] = [];
	let net = 0;
	let chains = 0;
	const carried = (member: Placed): boolean => ledger.omitted.has(branch[Math.max(member.start, ledger.horizon)].id);
	const accept = (plan: Plan) => {
		const pass = plan.net >= policy.minNetTokens || plan.members.every(carried);
		for (const member of plan.members) {
			verdicts.push(pass ? { id: member.candidate.id, key: member.candidate.key, verdict: "pruned", netTokens: plan.net } : { id: member.candidate.id, key: member.candidate.key, verdict: "deferred", reason: `净回收 ${plan.net} 不足 ${policy.minNetTokens}` });
		}
		if (!pass) return;
		tasks.push(...plan.tasks);
		omit.push(...plan.omit);
		replace.push(...plan.replace);
		disclosed.push(...plan.disclosed);
		net += plan.net;
		chains += 1;
	};
	let chain: Plan[] = [];
	let merged: Plan | null = null;
	const settleChain = () => {
		if (merged && merged.net >= policy.minNetTokens) accept(merged);
		else for (const plan of chain) accept(plan);
		chain = [];
		merged = null;
	};
	for (const group of groups) {
		const plan = planSpan(branch, index, ledger, policy, group, group[0].start, Math.max(...group.map((item) => item.end)));
		if (plan.blocked) {
			if (chain.length) settleChain();
			for (const member of group) verdicts.push({ id: member.candidate.id, key: member.candidate.key, verdict: "deferred", reason: plan.blocked });
			continue;
		}
		const head = chain[0];
		if (!head) {
			chain = [plan];
			merged = plan;
			continue;
		}
		const reach = chain[chain.length - 1].end;
		const linked = !regions.some(({ from, to }) => from <= plan.start && to > reach + 1);
		const joined: Plan | null = linked ? planSpan(branch, index, ledger, policy, [...chain.flatMap((item) => item.members), ...plan.members], head.start, plan.end) : null;
		if (joined && !joined.blocked && (joined.net >= policy.minNetTokens || (merged as Plan).net < policy.minNetTokens)) {
			chain = [...chain, plan];
			merged = joined;
		} else {
			settleChain();
			chain = [plan];
			merged = plan;
		}
	}
	if (chain.length) settleChain();
	const record: CommittedRecord | null = tasks.length
		? { kind: "committed", trigger, tasks, omitted: omit.map((position) => branch[position].id), replaced: replace.map((position) => branch[position].id), disclosed: disclosed.length, netTokens: net, chains }
		: null;
	return { record, verdicts, text: record ? retentionText(history(ledger, branch, tasks), disclosed, policy.historyKeep) : "" };
}

export function history(ledger: Ledger, branch: BranchEntry[], fresh: TaskRecord[]): TaskRecord[] {
	const past: TaskRecord[] = [];
	for (const record of ledger.committed) {
		for (const task of record.tasks) {
			const at = branch.findIndex((entry) => entry.id === task.endId);
			if (at === -1 || at >= ledger.horizon) past.push(task);
		}
	}
	return [...past, ...fresh];
}

export function firstSentence(text: string): string {
	const cut = text.search(/[。!?\n]/);
	const head = cut === -1 ? text : text.slice(0, cut);
	return head.trim() || "(无)";
}

export function disclosureLine(entry: BranchEntry): string {
	const head = firstSentence(contentText(entry.content));
	return `${entry.customType} — ${head.length > DISCLOSURE_CHARS ? `${head.slice(0, DISCLOSURE_CHARS)}…` : head}`;
}

export function disclosureLines(disclosed: string[]): string[] {
	return [`披露:一并剪掉不属于上述任务的条目 ${disclosed.length} 条(类型与首句):`, ...disclosed.map((line) => `- ${line}`)];
}

export function retentionText(tasks: TaskRecord[], disclosed: string[], keep: number): string {
	const lines = [RETENTION_HEAD, RETENTION_NOTE, ""];
	const full = Math.max(0, tasks.length - keep);
	for (const [at, task] of tasks.entries()) {
		if (at < full) {
			lines.push(`- 已完成任务 #${task.id} — ${task.text}:${firstSentence(task.completion)}`);
			continue;
		}
		lines.push(`## 已完成任务 #${task.id} — ${task.text}`, `完成描述:${task.completion.trim() || "(无)"}`, `原始区间:条目 ${task.startId}…${task.endId}(完成调用 ${task.doneCallId})`);
		if (task.changes.length) {
			lines.push("变更清单:");
			for (const change of task.changes) lines.push(`  ${change.path}  +${change.plus}${change.minus ? ` −${change.minus}` : ""}(第 ${change.version} 版)`);
		}
		lines.push("");
	}
	if (disclosed.length > 0) lines.push(...disclosureLines(disclosed));
	return lines.join("\n");
}

export function draftsFor(record: CommittedRecord | null, evaluation: EvaluationRecord, previousRetentionId: string | undefined, text: string): Draft[] {
	const drafts: Draft[] = [];
	if (record) {
		for (const targetId of record.omitted) drafts.push({ type: "context_edit", targetId, replacement: null });
		for (const targetId of record.replaced) drafts.push({ type: "context_edit", targetId, replacement: { content: [{ type: "text", text: PLACEHOLDER }] } });
		if (previousRetentionId) drafts.push({ type: "context_edit", targetId: previousRetentionId, replacement: null });
	}
	drafts.push({ type: "custom", customType: LEDGER_ENTRY, data: evaluation });
	if (record) drafts.push({ type: "custom_message", customType: RETENTION_ENTRY, content: text, display: true, details: record });
	return drafts;
}

export function underPressure(ledger: Ledger, policy: PrunePolicy, waterTokens: number | null): boolean {
	if (waterTokens === null || policy.peakBudgetTokens === null) return false;
	let predicted = 0;
	for (const task of ledger.tasks.values()) {
		if (task.status !== "done") predicted += task.type === "write" ? DEFAULTS.writeTokens : DEFAULTS.exploreTokens;
	}
	return waterTokens + predicted > policy.peakBudgetTokens;
}

export function reportOf(ledger: Ledger, policy: PrunePolicy): string {
	const active = [...ledger.tasks.values()].find((task) => task.status === "in_progress");
	const last = ledger.evaluations[ledger.evaluations.length - 1];
	const lines = [`任务级剪裁:${policy.enabled ? "开" : "关"};最小净回收 ${policy.minNetTokens} token;历史段留 ${policy.historyKeep} 个`];
	lines.push(`候选 ${ledger.candidates.length} 个待评估${active ? `;进行中 #${active.id}` : ""};已剪 ${ledger.committed.length} 次、任务 ${ledger.committed.reduce((sum, record) => sum + record.tasks.length, 0)} 个、条目 ${ledger.omitted.size + ledger.replaced.size} 条`);
	if (!last) lines.push("尚未评估");
	else {
		const count = (verdict: string): number => last.verdicts.filter((item) => item.verdict === verdict).length;
		lines.push(`最近评估(${last.trigger},水位 ${last.waterTokens ?? "未知"}):剪 ${count("pruned")} / 推迟 ${count("deferred")} / 作废 ${count("invalid")}`);
		for (const item of last.verdicts) lines.push(`  #${item.id} ${item.verdict}${item.reason ? `:${item.reason}` : ""}${item.netTokens !== undefined ? `(净回收 ${item.netTokens})` : ""}`);
	}
	return lines.join("\n");
}

export function syncLedger(ledger: Ledger, branch: BranchEntry[]): { ledger: Ledger; from: number } {
	const intact = branch.length >= ledger.folded && (ledger.folded === 0 || branch[ledger.folded - 1]?.id === ledger.leafId);
	if (intact) return { ledger, from: ledger.folded };
	const fresh = emptyLedger();
	return { ledger: fresh, from: 0 };
}

export default async function (pi: ExtensionAPI) {
	const token = {};
	publishPresence(token, true);
	let ledger = emptyLedger();
	let compacting = false;
	const settingsOf = (ctx: ExtensionContext): PrunePolicy => policyOf((pi.getSettings?.() as { taskPrune?: PruneSettings } | undefined)?.taskPrune, ctx.getContextUsage?.()?.contextWindow);
	const branchOf = (ctx: ExtensionContext): BranchEntry[] => ctx.sessionManager.getBranch() as never;
	const rebuild = (ctx: ExtensionContext) => {
		ledger = foldLedger(emptyLedger(), branchOf(ctx), 0);
		ledger.sawTrigger = null;
	};
	pi.on("session_start", async (_event, ctx) => rebuild(ctx));
	pi.on("session_tree", async (_event, ctx) => rebuild(ctx));
	pi.on("session_before_compact", async () => {
		compacting = true;
	});
	pi.on("session_compact", async () => {
		compacting = false;
	});
	pi.on("session_compact_failed", async () => {
		compacting = false;
	});
	pi.on("session_shutdown", async () => publishPresence(token, false));
	pi.on("turn_end", async (event, ctx) => {
		const branch = branchOf(ctx);
		const synced = syncLedger(ledger, branch);
		ledger = foldLedger(synced.ledger, branch, synced.from);
		const policy = settingsOf(ctx);
		let trigger = ledger.sawTrigger;
		ledger.sawTrigger = null;
		if (!policy.enabled || compacting) return;
		if (ledger.fresh) {
			ledger.fresh = false;
			ledger.idleTurns = 0;
		} else if (ledger.candidates.length && policy.requirePressure && policy.idleTurns > 0) {
			ledger.idleTurns += 1;
			const usage = ctx.getContextUsage?.();
			if (!trigger && ledger.idleTurns >= policy.idleTurns && underPressure(ledger, policy, usage?.tokens ?? null)) trigger = "idle";
		} else ledger.idleTurns = 0;
		if (!trigger || !ledger.candidates.length) return;
		const evaluation = evaluate(branch, ledger, policy, trigger, ctx.getContextUsage?.()?.tokens ?? null);
		const last = { kind: "evaluation", trigger, waterTokens: ctx.getContextUsage?.()?.tokens ?? null, minNetTokens: policy.minNetTokens, verdicts: evaluation.verdicts } as EvaluationRecord;
		ledger.evaluations.push(last);
		ledger.pending = last;
		const previous = ledger.retentionIds[ledger.retentionIds.length - 1];
		const rolled = evaluation.record && previous && !ledger.omitted.has(previous) ? previous : undefined;
		return { entries: [...event.entries, ...draftsFor(evaluation.record, last, rolled, evaluation.text)] };
	});
	pi.registerCommand("prune", {
		description: "显示任务级剪裁的暗账:候选、最近评估、累计剪裁",
		handler: async (_args, ctx) => {
			ctx.ui.notify(reportOf(ledger, settingsOf(ctx)), "info");
		},
	});
}
