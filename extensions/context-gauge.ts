import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export const WARN_RATIO = 0.3;
export const URGENT_RATIO = 0.5;
export const REPORT_INTERVAL_MS = 5 * 60 * 1000;
export const PCT_BUCKET = 0.05;
export const CLOSING_MOST_MS = 10 * 60 * 1000;
export const CLOSING_LEAST_MS = 2 * 60 * 1000;
export const CLOSING_SHARE = 0.1;
const MINUTE_MS = 60 * 1000;

export type DDL = { start: number; deadline: number };
export type Gate = { report: boolean; tier: number; bucket: number };

export function formatTokens(tokens: number): string {
	return tokens >= 1000 ? `${Math.round(tokens / 1000)}k` : String(tokens);
}

export function clockLine(now = new Date()): string {
	const pad = (n: number) => String(n).padStart(2, "0");
	const week = ["日", "一", "二", "三", "四", "五", "六"][now.getDay()];
	const offsetHours = -now.getTimezoneOffset() / 60;
	const tz = `UTC${offsetHours >= 0 ? "+" : ""}${Number.isInteger(offsetHours) ? offsetHours : offsetHours.toFixed(1)}`;
	return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())} 周${week}(${tz})`;
}

export function parseDDL(text: string | undefined, now = new Date()): number | null {
	const given = text?.trim() ?? "";
	const span = given.match(/^\+?(\d+(?:\.\d+)?)\s*(m|h)$/);
	if (span) return Number(span[1]) > 0 ? now.getTime() + Number(span[1]) * (span[2] === "h" ? 60 : 1) * MINUTE_MS : null;
	const full = given.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?$/);
	const clock = given.match(/^(\d{1,2}):(\d{2})$/);
	if (!full && !clock) return null;
	const parts = full
		? [Number(full[1]), Number(full[2]), Number(full[3]), Number(full[4]), Number(full[5]), Number(full[6] ?? 0)]
		: [now.getFullYear(), now.getMonth() + 1, now.getDate(), Number(clock![1]), Number(clock![2])];
	const at = new Date(parts[0], parts[1] - 1, parts[2], parts[3], parts[4], parts[5] ?? 0);
	const [year, month, day, hour, minute, second] = [at.getFullYear(), at.getMonth() + 1, at.getDate(), at.getHours(), at.getMinutes(), at.getSeconds()];
	const asWritten = year === parts[0] && month === parts[1] && day === parts[2] && hour === parts[3] && minute === parts[4] && second === (parts[5] ?? 0);
	return asWritten && at.getTime() > now.getTime() ? at.getTime() : null;
}

export function closingAt(ddl: DDL): number {
	return ddl.deadline - Math.min(CLOSING_MOST_MS, Math.max(CLOSING_LEAST_MS, (ddl.deadline - ddl.start) * CLOSING_SHARE));
}

export function ddlLine(ddl: DDL, nowMs = Date.now()): string {
	const minutes = (ms: number) => Math.floor(ms / MINUTE_MS);
	const elapsed = `已过 ${minutes(nowMs - ddl.start)} 分`;
	if (nowMs >= ddl.deadline) return `${elapsed} / DDL 已过 ${minutes(nowMs - ddl.deadline)} 分 ⚠ 已过 DDL:停止探索,写交付物并登记`;
	const left = `剩 ${minutes(ddl.deadline - nowMs)} 分`;
	return nowMs >= closingAt(ddl) ? `${elapsed} / ${left} ⚠ 快到 DDL:停止探索,写交付物并登记` : `${elapsed} / ${left}`;
}

export function gaugeLine(tokens: number | null, contextWindow: number, now = new Date(), ddl: DDL | null = null): string {
	const time = ddl ? ddlLine(ddl, now.getTime()) : clockLine(now);
	if (tokens === null) return `[ddl ${time}]`;
	const pct = Math.round((tokens / contextWindow) * 100);
	const where = `${formatTokens(tokens)}/${formatTokens(contextWindow)}`;
	if (pct >= Math.round(URGENT_RATIO * 100)) {
		return `[ctx ${pct}% ${where} ⚠ 水位已过半,立刻用 compact 压缩自己(摘要带 fold-index) | ${time}]`;
	}
	if (pct >= Math.round(WARN_RATIO * 100)) {
		return `[ctx ${pct}% ${where} 水位已高,留意 compact 时机 | ${time}]`;
	}
	return `[ctx ${pct}% ${where} | ${time}]`;
}

export function shouldReport(tokens: number | null, contextWindow: number, lastReportAt: number, lastTier: number, lastBucket: number, nowMs: number, ddl: DDL | null = null): Gate {
	const ratio = tokens === null ? null : tokens / contextWindow;
	const tier = ratio === null ? 0 : ratio >= URGENT_RATIO ? 2 : ratio >= WARN_RATIO ? 1 : 0;
	const bucket = ratio === null ? lastBucket : Math.floor(ratio / PCT_BUCKET);
	const due = nowMs - lastReportAt >= REPORT_INTERVAL_MS;
	const byWater = ratio !== null && ((tier === 0 && bucket !== lastBucket) || tier >= 2 || tier > lastTier);
	const closing = ddl !== null && nowMs >= closingAt(ddl);
	return { report: due || byWater || closing, tier, bucket };
}

export default async function (pi: ExtensionAPI) {
	const { Type } = await import("typebox");
	let lastReportAt = 0;
	let lastTier = 0;
	let lastBucket = -1;
	let ddl: DDL | null = null;
	const reset = () => {
		lastReportAt = 0;
		lastTier = 0;
		lastBucket = -1;
	};
	pi.on("session_start", async () => {
		reset();
		ddl = null;
	});
	pi.on("session_compact", async () => {
		reset();
	});
	pi.on("tool_result", async (event, ctx) => {
		const usage = ctx.getContextUsage();
		const water = usage && usage.tokens != null ? usage : null;
		if (!water && !ddl) return;
		const nowMs = Date.now();
		const gate = shouldReport(water?.tokens ?? null, water?.contextWindow ?? 0, lastReportAt, lastTier, lastBucket, nowMs, ddl);
		if (!gate.report) return;
		lastReportAt = nowMs;
		lastTier = gate.tier;
		lastBucket = gate.bucket;
		const appended = [...event.content, { type: "text" as const, text: gaugeLine(water?.tokens ?? null, water?.contextWindow ?? 0, new Date(nowMs), ddl) }];
		return event.structuredContent === undefined
			? { content: appended }
			: { content: appended, structuredContent: event.structuredContent };
	});
	pi.registerTool({
		name: "setDDL",
		label: "DDL",
		description:
			"Sets a deadline for the work at hand. From then on the [ctx ...] gauge line in tool results shows, to the minute, the time passed and the time left instead of the clock, every 5 minutes; near the deadline it asks to stop exploring and write up. deadline is a span (+40m, +2h) or a moment still to come (15:30, 2026-12-03T15:30). Call it without deadline to cancel.",
		parameters: Type.Object({
			deadline: Type.Optional(Type.String({ description: "+40m / +2h, or 15:30 / 2026-12-03T15:30; omit to cancel" })),
		}),
		async execute(_toolCallId, params) {
			const now = new Date();
			const had = ddl !== null;
			let text = "没有设过 DDL。";
			if (!params.deadline?.trim()) {
				ddl = null;
				if (had) text = "DDL 已取消,报时恢复为时钟。";
			} else {
				const deadline = parseDDL(params.deadline, now);
				if (deadline === null) {
					text = `认不出或已经过去的期限「${params.deadline.trim()}」:写 +40m、+2h 这样的时长,或 15:30、2026-12-03T15:30 这样的将来时刻。`;
				} else {
					ddl = { start: now.getTime(), deadline };
					text = `DDL 已设:${ddlLine(ddl, now.getTime())}。之后每 5 分钟报一次,快到点时提醒收尾。`;
				}
			}
			lastReportAt = 0;
			return { content: [{ type: "text", text }], details: { set: ddl !== null } };
		},
	});
}
