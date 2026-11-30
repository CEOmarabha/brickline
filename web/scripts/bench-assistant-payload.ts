// BricklineBench B-AI-1 (docs/23): request-body and tool-result sizes for the assistant, with no network.
// Runs the real tools on web/data/snapshot.json and captures what askAssistant would send to Anthropic.
//   cd web && env -u DATABASE_URL npm run bench:assistant > /tmp/assistant-payload.json
import { askAssistant, emptyUsage } from "@/lib/assistant";
import { runTool, TOOL_DEFS, type ToolContext } from "@/lib/assistant-tools";
import { getSnapshot } from "@/lib/snapshot";

const QUESTION = "What are my best leads this week and which neighborhoods are heating up?";

async function main() {
  const snap = await getSnapshot();
  const ws = {
    id: "bench",
    name: "",
    businessName: "",
    trade: "porch",
    target: "porch",
    areas: [],
    phone: "",
    mailingAddress: "",
    holdoutPct: 0,
    licenseNo: "",
    configured: true,
    signedIn: true,
  } as unknown as ToolContext["ws"];
  const ctx: ToolContext = {
    snap,
    ws,
    owner: "bench:owner",
    statuses: new Map(),
    rates: { individual: null, company: null },
    outcomes: {
      rows: [],
      revenue: { worked: 0, won: 0, wonWithValue: 0, totalWonValue: 0, medianJobValue: null, revenuePerWorkedLead: null },
      permitJobValue: snap.trades.porch.jobValue,
    },
  };

  const leadId = (snap.leads.find((l) => l.trade === "porch") ?? snap.leads[0]).id;
  const calls: [string, Record<string, unknown>][] = [
    ["search_leads", { status: "open", sort: "priority", limit: 6 }],
    ["search_leads", { status: "all", sort: "value", limit: 15 }],
    ["get_lead", { lead_id: leadId }],
    ["neighborhood_stats", { sort_by: "growth", limit: 5 }],
    ["neighborhood_stats", { sort_by: "open_leads", limit: 20 }],
    ["competitors", {}],
    ["pipeline", {}],
    ["my_results", {}],
    ["suggested_moves", {}],
    ["commercial_projects", { limit: 15 }],
    ["commercial_opportunities", { list: "new_business", limit: 15 }],
    ["commercial_opportunities", { list: "open_trades", limit: 15 }],
    ["outreach_status", {}],
    ["draft_email", { lead_id: leadId }],
    ["deals_status", {}],
  ];
  const toolResults = [];
  for (const [name, input] of calls) {
    const started = performance.now();
    let out: unknown;
    try {
      out = await runTool(name, input, ctx);
    } catch (error) {
      out = { error: String(error) };
    }
    toolResults.push({ name, input, chars: JSON.stringify(out).length, ms: Math.round(performance.now() - started) });
  }

  const requestBodies: { round: number; total: number; system: number; tools: number; messages: number }[] = [];
  process.env.ANTHROPIC_API_KEY = "bench-no-network";
  globalThis.fetch = (async (_url: unknown, init?: { body?: string }) => {
    const round = requestBodies.length;
    const body = JSON.parse(init?.body ?? "{}");
    requestBodies.push({
      round,
      total: (init?.body ?? "").length,
      system: JSON.stringify(body.system).length,
      tools: JSON.stringify(body.tools).length,
      messages: JSON.stringify(body.messages).length,
    });
    const content =
      round === 0
        ? [
            { type: "tool_use", id: "t1", name: "search_leads", input: { status: "open", sort: "priority", limit: 6 } },
            { type: "tool_use", id: "t2", name: "neighborhood_stats", input: { sort_by: "growth", limit: 5 } },
          ]
        : [{ type: "text", text: "ok" }];
    return new Response(JSON.stringify({ content, stop_reason: round === 0 ? "tool_use" : "end_turn" }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  }) as typeof fetch;
  const usage = emptyUsage();
  await askAssistant([{ role: "user", content: QUESTION }], ctx, usage);

  console.log(
    JSON.stringify(
      {
        question: QUESTION,
        toolCount: TOOL_DEFS.length,
        toolDefsChars: JSON.stringify(TOOL_DEFS).length,
        toolResults,
        requestBodies,
        usage,
      },
      null,
      2,
    ),
  );
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
