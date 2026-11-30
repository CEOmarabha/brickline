import type { ToolContext } from "@/lib/assistant-tools";
import { isAllowedOrigin } from "@/lib/allowed-origins";
import {
  type AssistantUsage,
  askAssistant,
  assistantConfigured,
  type ChatTurn,
  emptyUsage,
  QUICK_QUESTIONS,
  type QuickKey,
  quickAnswer,
} from "@/lib/assistant";
import { sql } from "@/lib/db";
import { getOutcomes } from "@/lib/outcomes";
import { getSnapshot } from "@/lib/snapshot";
import { getStatuses, getWorkspace, viewerId } from "@/lib/workspace";

const MAX_TURNS = 20;
const MAX_CHARS = 4000;
const HOURLY_LIMIT = 60;

function json(body: unknown, status = 200) {
  return Response.json(body, { status, headers: { "cache-control": "private, no-store" } });
}

/** Counts this request in the owner's clock-hour window and returns the new count. One upsert, so it is atomic. */
async function takeHourlySlot(owner: string): Promise<number> {
  const rows = await sql<{ requests: number }>(
    `insert into assistant_rate_window (owner_id, window_start, requests)
     values ($1, date_trunc('hour', now()), 1)
     on conflict (owner_id, window_start) do update set requests = assistant_rate_window.requests + 1
     returning requests`,
    [owner],
  );
  return rows[0]?.requests ?? Number.POSITIVE_INFINITY;
}

async function recordUsage(owner: string, usage: AssistantUsage, latencyMs: number, outcome: "ok" | "error") {
  try {
    await sql(
      `insert into assistant_usage (owner_id, model, outcome, rounds, tool_calls, tool_result_chars,
         input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, latency_ms)
       values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)`,
      [
        owner,
        usage.model,
        outcome,
        usage.rounds,
        usage.toolCalls,
        usage.toolResultChars,
        usage.inputTokens,
        usage.outputTokens,
        usage.cacheReadTokens,
        usage.cacheWriteTokens,
        latencyMs,
      ],
    );
  } catch (error) {
    console.error("assistant usage:", error instanceof Error ? error.message : error);
  }
}

export async function POST(request: Request) {
  // Browsers send Origin on cross-site POSTs; reject any that don't match this app's host.
  const origin = request.headers.get("origin");
  const host = request.headers.get("x-forwarded-host") ?? request.headers.get("host");
  if (origin && !isAllowedOrigin(origin, host)) return json({ error: "Bad origin" }, 403);
  const owner = await viewerId();
  if (!owner) return json({ error: "Sign in required" }, 401);

  let body: { messages?: unknown; quick?: unknown };
  try {
    const parsed: unknown = await request.json();
    if (typeof parsed !== "object" || parsed === null) return json({ error: "Invalid JSON" }, 400);
    body = parsed;
  } catch {
    return json({ error: "Invalid JSON" }, 400);
  }

  const [snap, ws, statuses, outcomes] = await Promise.all([getSnapshot(), getWorkspace(), getStatuses(), getOutcomes()]);
  const ctx: ToolContext = { snap, ws, owner, statuses, rates: outcomes.rates, outcomes };

  if (typeof body.quick === "string") {
    if (!Object.hasOwn(QUICK_QUESTIONS, body.quick)) return json({ error: "Unknown question" }, 400);
    return json({ reply: await quickAnswer(body.quick as QuickKey, ctx), tools: [], mode: "quick" });
  }

  if (!assistantConfigured()) {
    return json({ error: "The AI assistant isn't connected yet. Quick questions still work." }, 503);
  }

  const raw = Array.isArray(body.messages) ? body.messages : [];
  const history: ChatTurn[] = raw
    .slice(-MAX_TURNS)
    .filter(
      (m): m is ChatTurn =>
        typeof m === "object" &&
        m !== null &&
        ((m as ChatTurn).role === "user" || (m as ChatTurn).role === "assistant") &&
        typeof (m as ChatTurn).content === "string",
    )
    .map((m) => ({ role: m.role, content: m.content.slice(0, MAX_CHARS) }));
  if (history.length === 0 || history[history.length - 1].role !== "user") {
    return json({ error: "Send a question" }, 400);
  }
  while (history.length > 0 && history[0].role !== "user") history.shift();

  if ((await takeHourlySlot(owner)) > HOURLY_LIMIT) {
    return json({ error: "Hourly assistant limit reached. Try again soon." }, 429);
  }

  const usage = emptyUsage();
  const started = Date.now();
  try {
    const { reply, tools } = await askAssistant(history, ctx, usage);
    await recordUsage(owner, usage, Date.now() - started, "ok");
    return json({ reply, tools, mode: "ai" });
  } catch (error) {
    console.error("assistant:", error instanceof Error ? error.message : error);
    await recordUsage(owner, usage, Date.now() - started, "error");
    return json({ error: "The assistant couldn't answer right now. Try again in a moment." }, 502);
  }
}
