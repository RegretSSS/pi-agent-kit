import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const BUDGETED_AS = { xhigh: "high", max: "high" } as const;
const DEFAULT_BUDGETS = { minimal: 1024, low: 2048, medium: 8192, high: 16384 } as const;

type Level = keyof typeof BUDGETED_AS;
type Clamped = keyof typeof DEFAULT_BUDGETS;
type Body = { model?: unknown; thinking?: { type?: unknown; budget_tokens?: unknown; display?: unknown }; output_config?: unknown };
type Declared = { api?: unknown; reasoning?: unknown; thinkingLevelMap?: Record<string, unknown> };

export function budgetedAs(level: unknown): Clamped | undefined {
	return typeof level === "string" && level in BUDGETED_AS ? BUDGETED_AS[level as Level] : undefined;
}

export function budgetOf(budgets: Partial<Record<Clamped, number>> | undefined, clamped: Clamped): number {
	return budgets?.[clamped] ?? DEFAULT_BUDGETS[clamped];
}

export function declaredEffort(model: Declared | undefined, level: unknown): string | undefined {
	if (!model?.reasoning || model.api !== "anthropic-messages" || budgetedAs(level) === undefined) return undefined;
	const effort = model.thinkingLevelMap?.[level as string];
	return typeof effort === "string" ? effort : undefined;
}

export function asEffort(payload: unknown, effort: string, expectedBudget: number): unknown {
	if (!payload || typeof payload !== "object") return undefined;
	const body = payload as Body;
	if (body.thinking?.type !== "enabled" || body.thinking.budget_tokens !== expectedBudget || body.output_config !== undefined) return undefined;
	const display = typeof body.thinking.display === "string" ? body.thinking.display : "summarized";
	return { ...body, thinking: { type: "adaptive", display }, output_config: { effort } };
}

export default function (pi: ExtensionAPI) {
	pi.on("before_provider_request", (event, ctx) => {
		const clamped = budgetedAs(ctx.thinkingLevel);
		const effort = declaredEffort(ctx.model, ctx.thinkingLevel);
		const body = event.payload;
		if (clamped === undefined || effort === undefined || !body || typeof body !== "object") return undefined;
		if ((body as Body).model !== ctx.model?.id) return undefined;
		return asEffort(body, effort, budgetOf(pi.getSettings?.()?.thinkingBudgets, clamped));
	});
}
