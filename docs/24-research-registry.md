# 24 — Research registry: technologies, AI inference economics, agent capabilities

*v1, 2026-11-28 (Directive V2 §6, §7 and the AI-inference addendum). A registry, not an install list. Facts in the tables (canonical repository, license as GitHub reports it, last push, description) were read from the GitHub API and READMEs on 2026-11-28; "NOASSERTION" means GitHub could not detect a single standard license, so read the LICENSE file before use. Nothing here has been installed or benchmarked on Brickline unless the Status column says so.*

Priority: **P1** evaluate now, **P2** next quarter or when its workstream starts, **P3** later or narrow use, **Hold** missing facts, **Reject** conflicts with the directive's rules.

## 1. The six repositories from the founder's screenshots

| Candidate | Verified facts | Brickline use | Concerns | Priority |
| --- | --- | --- | --- | --- |
| **Cloudflare Security Audit** — `cloudflare/security-audit-skill` (MIT, pushed 2026-09-14) | Six phases confirmed in its README: reconnaissance (architecture, trust boundaries, `coverage-ledger.json`); coverage-led hunting with isolated hunters; candidate validation by a fresh verifier that tries to disprove each finding; structured `confirmed` / `needs_validation` / `rejected` records validated against `report-schema.json`; independent record verification; reporting. Hunting classes include AI/LLM, auth, resource exhaustion and data isolation. README: "a single run found roughly half of the vulnerabilities that repeated runs found in total." | Run it on Brickline (X19) after the critical owner action; reuse its verifier-disproves-finder pattern for every agent audit (performance, cost, data quality). | Requires an OS-enforced sandbox with external networking disabled for target-controlled builds and tests; on a networked cloud VM restrict it to source review. | **P1** |
| **OpenMausBot** — `milind-soni/OpenMausBot` (Apache-2.0, pushed 2026-11-28) | "Open-source Grok Bot alternative": a chat app of bots, each a local `claude`/`codex`/`grok` CLI "on your existing logins and subscriptions", each with a cloud Linux desktop, local VM or (opt-in) the host computer, 500+ apps via Composio, and approval cards for risky actions. | Pattern for computer-use research workers (Event Radar research agent, vendor price research) as the layer above deterministic extraction and Playwright (`docs/25` §5). | Running business automation on consumer subscriptions may break provider terms; Composio adds a third party to data flows. The screenshot note about separately licensed enterprise parts was not visible in the README and is unverified. | **P3** |
| **DSH Free Model** | No repository by that name was found. The closest matches are DeepSeek Harness (DSH) free-model plugins; `FishBottle7/opencode2dsh` (MIT) states its requests "leave your machine looking exactly like traffic from the OpenCode CLI (same user agent, same correlation headers)" to use OpenCode Zen's anonymous free lane. | None until the exact project is identified. | Impersonating another client to draw a free lane is the quota circumvention the directive forbids. | **Reject** (opencode2dsh); **Hold** for the founder's exact URL |
| **Impeccable** — `pbakaus/impeccable` (Apache-2.0, pushed 2026-11-29) | "The design vocabulary for your coding agent": polish, critique, audit commands. | The phone-intake screen and the three-package comparison (`docs/26`) when they are built. | Load only for UI work. | **P2** |
| **Hallmark** | Not located on GitHub by name in this session. | Customer-facing estimate and landing pages, later. | Need the URL. | **Hold** |
| **Sherlock** — `sherlock-project/sherlock` (MIT, pushed 2026-11-28) | "Hunt down social media accounts by username across social networks." | Candidate public profiles for *businesses and organizations* already identified (a vendor's Instagram business page), as unverified evidence. | Same username ≠ same entity; never run on private individuals (block-party hosts, homeowners). Output is a candidate, never an automatic link. | **P3** |

## 2. AI inference economics and model gateways

### 2.1 Gateways and free-capacity aggregators

| Candidate | Verified facts | Role for Brickline | Priority |
| --- | --- | --- | --- |
| **LiteLLM** — `BerriAI/litellm` (NOASSERTION, pushed 2026-11-29) | "AI Gateway. Rust core with Python SDK. Call 100+ LLM APIs in OpenAI (or native) format with cost tracking, guardrails…" | Controlled production gateway candidate: one OpenAI-compatible endpoint, budgets, per-key spend. Confirm which directories are open source before self-hosting. | **P2** |
| **OmniRoute** — `cheaper-inference/OmniRoute` (MIT, pushed 2026-11-29) | "Bring your own provider accounts. These are third-party free tiers, not a token grant." Its own budget card: **"~11.3B as others count · ~90M real"** free tokens a month; providers marked `tos: avoid` are excluded from automatic routing; strategies include quota-weighted, reset-aware and subscription-first; provider circuit breakers. | Orchestration candidate to benchmark against LiteLLM; disable subscription/OAuth pools and anything marked `tos: avoid`. | **P2** |
| **FreeLLMAPI** — `tashfeenahmed/freellmapi` (MIT, pushed 2026-11-29) | README disclaimer: **"for personal experimentation and learning, not production."** Includes a per-provider terms review for "a personal, single-user proxy"; key rotation; a signed model catalog from freellmapi.co (live for paid installs, monthly snapshot for free ones). | Developer sandbox on public (S0) data only, to discover which free models are worth benchmarking. Not in the product path. | **P3** |
| **DSH free-model plugins** | See §1. | — | **Reject** / **Hold** |
| **Ollama** — `ollama/ollama` (MIT) · **llama.cpp** — `ggml-org/llama.cpp` (MIT) · **vLLM** — `vllm-project/vllm` (Apache-2.0) | Local and self-hosted inference. | Local pool for S2/S3 data and background classification; the scanner already accepts `OPENAI_BASE_URL=http://localhost:11434/v1` (D-030). vLLM only if volume justifies a GPU. | **P2** (Ollama), **P3** (vLLM) |
| **OpenRouter** | Hosted router; terms, prices and data policy not re-checked this session [U]. | Low-cost pool for S0 workloads via the existing OpenAI-compatible path. | **P2** |

**What the evidence says about "free capacity".** OmniRoute's own catalog counts ~90M usable free tokens a month, not the 11.3B headline. FreeLLMAPI tells users not to run production on it. Free tiers change weekly and often bar commercial use or permit training on submitted data. Treat free capacity as a background bonus for public-data work. It is not a foundation for the product.

### 2.2 Intelligence waterfall

Each task goes down the ladder only as far as quality needs; escalation is decided by task difficulty, measured confidence, business value, urgency and the data class (§2.3).

| Step | What answers | Brickline examples today | Next |
| --- | --- | --- | --- |
| 1. Verified cached result | Stored answer with provenance | snapshot JSON, `event_lead.content_hash`, web contact cache (30 days) | exact-result cache for LLM extractions keyed by content hash |
| 2. Deterministic processing | SQL, regex, parsers, math | warehouse build, trade regex, `rule_extract`, Eventbrite URL parsing, JSON-LD (X10), pricing math | most new parsing lands here first |
| 3. Local or free model | Ollama / free tier on S0 data | `OPENAI_BASE_URL` path in `event_extract.py` | B-INT/B-EVT decide whether it is good enough |
| 4. Low-cost hosted model | Small paid model | Gemini OpenAI-compatible path | default for ambiguous public posts |
| 5. Frontier model | Anthropic Sonnet-class | the assistant; optional scanner extract | only where B-suite results show a gain |
| 6. Human | Founder review | review status on `/events?tab=scanner`, deal statuses | queue items the models disagree on |

### 2.3 Data classes and model pools

| Class | Contents | Allowed pools |
| --- | --- | --- |
| S0 public | public records, public pages, event listings | any pool, including free and experimental |
| S1 business contact | company names, business phones/emails from public sources | paid providers whose API terms exclude training; local |
| S2 founder operations | deals, vendor prices, margins, quotes, notes | approved paid providers with no-training terms; local |
| S3 private persons | owners' and hosts' names and addresses, customer details | local models, or one approved paid provider under D-028 minimization |
| S4 secrets | keys, cookies, session files | never sent to a model |

Pools: experimentation (S0 only), production (approved paid + local), sensitive (local + one approved provider), coding (the IDE agent), vision (B-MM winner), embeddings (local `fastembed`/sentence-transformers first), classification (cheapest B-INT pass), advanced reasoning (frontier, budgeted).

### 2.4 Provider and model registry (schema; values filled only when verified)

Fields per provider × model: endpoint and API style; pools and data classes allowed; price per 1M input/output/cached tokens **with verification date**; free quota and reset window **with verification date**; context window; structured-output support; vision; tool calling; measured p50/p95 latency and failure rate from Brickline traffic; B-suite scores; commercial-use permission; training-on-data policy; retention; region; last verified; verified by. Store as `research/registry/models.json` when the first benchmark (X23) runs. **No prices are recorded today; none were verified in this session.**

### 2.5 Rules

- No pooling of several accounts on one provider's free tier, no consumer-subscription reuse for automated business workloads, no client impersonation, no unofficial endpoints.
- Every provider gets a recorded terms check (commercial use, training, retention) before it carries anything above S0.
- Dollar caps per pool, enforced in code once the price table exists; the assistant's metering (migration 010) is the first input.
- Benchmark each gateway alone (direct API vs LiteLLM vs OmniRoute) on B-INT and B-EVT before choosing one.

## 3. Development and context engineering

| Candidate | Canonical repo (license, last push) | Brickline use | Overlap | Priority |
| --- | --- | --- | --- | --- |
| Graphify | `Graphify-Labs/graphify` (Apache-2.0, 2026-11-28) | queryable graph of code + docs + SQL schemas for architecture questions | HANDOFF repo map | P2 |
| Serena | `oraios/serena` (NOASSERTION, 2026-11-27) | semantic code retrieval/editing over MCP | IDE search | P3 |
| Superpowers | `obra/superpowers` (MIT, 2026-11-28) | engineering methodology skills (already available to agents in this environment) | — | in use via platform skills |
| Context7 | `upstash/context7` (MIT, 2026-11-28) | current library docs (Next.js 16, DuckDB 2) | `web/node_modules/next/dist/docs` | P2 |
| Repomix | `yamadashy/repomix` (MIT, 2026-11-28) | pack the repo for one-shot reviews | — | P3 |
| RTK | `rtk-ai/rtk` (Apache-2.0, 2026-11-29) | compress CLI output in agent sessions | — | P3 |
| Headroom | `headroomlabs-ai/headroom` (Apache-2.0, 2026-11-28) | compress tool outputs and logs before the model | `fitToolResult` (structure-preserving, this branch) | P3 |
| Planning with Files | `OthmanAdi/planning-with-files` (MIT, 2026-11-28) | file-based plans that survive context resets | HANDOFF + `docs/28` | P3 |
| Beads | `gastownhall/beads` (MIT, 2026-11-29; was `steveyegge/beads`) | agent task memory | HANDOFF next tasks | P3 |
| Claude-Mem | `thedotmack/claude-mem` (Apache-2.0, 2026-11-28) | session memory capture | HANDOFF | P3 |
| Anthropic Skills | `anthropics/skills` (no single license detected, 2026-11-16) | skill format reference | `.cursor/skills` | P2 (format) |
| Matt Pocock Skills | `mattpocock/skills` (MIT, 2026-11-27) | TypeScript engineering skills | — | P3 |
| Karpathy-inspired skills | `multica-ai/andrej-karpathy-skills` (no license detected, 2026-04-20; redirected from `forrestchang/…`) | coding-behavior rules | `.cursor/rules` | P3 |
| Everything Claude Code | `affaan-m/ECC` (MIT, 2026-11-23; redirected) | harness patterns | — | P3 |
| Gstack | `garrytan/gstack` (MIT, 2026-11-29) | opinionated role tools | — | P3 |
| Ponytail | not located as a repository; a third-party benchmark of "the ponytail Claude Code plugin" exists (`Deepusleepy/ponytail-benchmark`) | — | — | Hold |

## 4. Infrastructure, evaluation, data and optimization

| Candidate | Canonical repo (license, last push) | Brickline use | Priority |
| --- | --- | --- | --- |
| Cloudflare MCP servers / Agents (Code Mode) | `cloudflare/mcp-server-cloudflare` (Apache-2.0), `cloudflare/agents` (MIT) | Code Mode lets a model write one program that calls typed tools instead of many tool rounds. Measure the assistant's rounds per question from migration-010 data first; worth a challenger when median rounds ≥ 3 or the tool count passes ~30. | P2 (after metering data) |
| Model Context Protocol | `modelcontextprotocol/modelcontextprotocol` (NOASSERTION) | expose Brickline read-only tools to other agents | P3 |
| Promptfoo | `promptfoo/promptfoo` (MIT) | B-AI and B-INT eval runner, red-team probes | P1 (with B-INT) |
| Arize Phoenix | `Arize-ai/phoenix` (NOASSERTION) | LLM tracing and eval UI | P3 |
| OpenTelemetry | `open-telemetry/opentelemetry-python` (Apache-2.0) and JS SDK | traces for the app and the pipeline | P2 |
| Temporal | `temporalio/temporal` (MIT) | durable workflows | P3 (cron + idempotent jobs suffice today) |
| Playwright | `microsoft/playwright` (Apache-2.0) | in use: sessions and public-page fallback | in use |
| Firecrawl | `firecrawl/firecrawl` (**AGPL-3.0**) | hosted API is optional today; self-hosting a modified copy as a network service brings AGPL obligations | P3 |
| Crawl4AI | `unclecode/crawl4ai` (Apache-2.0) | self-hosted AI-oriented extraction | P2 (Event Radar) |
| Browser Use | `browser-use/browser-use` (MIT) | AI browser agents | P3 |
| Stagehand | `browserbase/stagehand` (MIT) | hybrid deterministic + AI browser steps | P3 |
| Jina Reader | `jina-ai/reader` (Apache-2.0) | in use as fallback; returned a human-check page for Eventbrite from the cloud VM | in use |
| Tavily | `tavily-ai/tavily-python` (MIT) | in use, optional search provider | in use |
| Hypothesis | `HypothesisWorks/hypothesis` (NOASSERTION) | property tests for pricing and packaging (B-PRICE) | P1 (with pricing) |
| py-spy / Scalene | `benfred/py-spy` (MIT), `plasma-umass/scalene` (Apache-2.0) | profile `snapshot.py`, `lifecycles.py` when the build is timed | P2 |
| DuckDB profiling | `duckdb/duckdb` (MIT) | in use: EXPLAIN ANALYZE confirmed the 15 scans | in use |
| Polars / Arrow / Parquet | `pola-rs/polars` (MIT), `apache/arrow` (Apache-2.0) | Parquet for raw pages and partitioned snapshots (X20) | P2 |
| PyO3 / Tokio (Rust) | `PyO3/pyo3` (Apache-2.0), `tokio-rs/tokio` (MIT) | only for a measured CPU-bound hotspot DuckDB cannot absorb; none found yet | P3 |
| OR-Tools / HiGHS / SciPy | `google/or-tools` (Apache-2.0), `ERGO-Code/HiGHS` (MIT), `scipy/scipy` (BSD-3) | package optimization once vendor counts make enumeration too slow (`docs/26` §6) | P2 |
| Optuna | `optuna/optuna` (MIT) | tune score weights against outcomes | P3 |
| RapidFuzz / Splink | `rapidfuzz/RapidFuzz` (MIT), `moj-analytical-services/splink` (MIT) | B-ER challengers to the token-set ratio | P2 |
| NetworkX | `networkx/networkx` (NOASSERTION) | entity graph analysis for `docs/27` | P3 |
| PydanticAI / DSPy / TextGrad | `pydantic/pydantic-ai` (MIT), `stanfordnlp/dspy` (MIT), `zou-group/textgrad` (MIT, last push 2025-07-25) | typed LLM outputs; prompt optimization against B-INT; TextGrad looks unmaintained | P2 / P2 / P3 |
| Docling / PaddleOCR | `docling-project/docling` (MIT), `PaddlePaddle/PaddleOCR` (Apache-2.0) | PDF schedules and flyer OCR (B-MM) | P2 |
| FastEmbed / Sentence Transformers | `qdrant/fastembed` (Apache-2.0), `huggingface/sentence-transformers` (Apache-2.0) | local embeddings for dedup and intent | P2 |

## 5. Agent capability registry

Agents load a capability when the task needs it; nothing below is injected into every session. `.cursor/rules/brickline-core.mdc` (always on) points here; the specialized rules load by description.

| Capability | Preferred tool or method | In this repo |
| --- | --- | --- |
| Orientation | `docs/HANDOFF.md` → this registry → workstream doc | `.cursor/rules/brickline-core.mdc` |
| Measurement and benchmarks | BricklineBench (`docs/23`) | `.cursor/rules/brickline-measure.mdc`, `.cursor/skills/brickline-bench/` |
| Privacy and data handling | D-027, D-028, `docs/22` §6 | `.cursor/rules/brickline-privacy.mdc` |
| Security audit | Cloudflare security-audit skill (P1) | not installed |
| Architecture questions | Graphify (P2) | not installed |
| Model routing | LiteLLM / OmniRoute after X23 | not installed |
| Browser collection | Playwright (in use), Crawl4AI (P2) | `engine/collect/social/browser.py` |
| Computer-use research | OpenMausBot pattern (P3) | — |
| Optimization | OR-Tools / HiGHS (P2) | — |
| UI work | Impeccable (P2) | — |
