# 22 — Engineering baseline: current state, measurements, security

*v1, 2026-11-28 (Brickline Master Directive V2, workstream A). Verified against `main` at `44a65ec` plus branch `cursor/directive-v2-baseline-a808`. Every number carries a label: **[M]** measured on 2026-11-28 on a 4-vCPU / 15 GB cloud VM (Node 22.23, Python 3.12, DuckDB 2.0.0); **[S]** read from source or an earlier finding; **[E]** estimate; **[U]** unknown or not observable from this environment. Nothing unlabeled is a measurement.*

Companion documents: `23-bricklinebench.md` (evaluation system), `24-research-registry.md` (technology and AI-inference research), `25-event-radar.md`, `26-vendor-pricing.md`, `27-cross-industry-model.md`, `28-roadmap-v2.md` (experiments, roadmap, open questions).

## 1. What changed since the 96ac5e15 review

The directive's static review read commit `96ac5e15`. Since then:

- **PR #1 and #2 (merged 2026-11-25):** daily event-lead scanner (`engine/leads/event_scan.py`, `engine/collect/event_feeds.py`, `engine/collect/social/`), authenticated Facebook/Instagram/TikTok collection with the team's sessions (D-029), the $0 path (OpenAI-compatible extraction, local review JSON, free Eventbrite pages, Tavily, Mac launchd; D-030), migration `009_event_leads.sql`. 56 files, +13,161 lines [M].
- **This branch:** request/LLM/stage metrics, the single-pass `permit_parties` build, the simulated-viewer guard, an atomic assistant limit with per-request metering (migration `010`), valid-JSON tool results, a CI workflow, the daily-scan gate fix, and these documents.

## 2. Capability inventory (verified)

Status: **operational** = runs in production or on a schedule today; **implemented** = code exists and was exercised, not scheduled; **partial** = works with known gaps; **missing**.

| Capability | Where | Status | Automated tests | Evidence |
| --- | --- | --- | --- | --- |
| Python intelligence engine | `engine/` (53 files, 16,574 lines) | operational (weekly refresh by an agent timer whose renewal after 2026-11-18 is unconfirmed) | 17% statement coverage of `engine/` [M] | `scripts/refresh-data.sh` |
| DuckDB warehouse | `engine/warehouse.py` → `data/warehouse.duckdb` | implemented; not present on this VM until the permits export today | `permit_parties` SQL equivalence test | §4.2 |
| Next.js app (35 routes) | `web/` | operational, published as private app `brickline-83d7` | 7 unit tests (new); browser suites live outside the repo (`/tmp/pt/*`) [S] | live gate answered HTTP 200 with the Cursor sign-in page [M] |
| Public-record collection | `engine/collect/{socrata,ptax,noaa,swdi,hmda,overture,clerk,archive,hfsrb}.py` | implemented; only permits exercised today | none | §4.2 |
| Deterministic trade classification | `engine/classify/trades.py` | operational | none | regex flags in the warehouse build |
| Historical backtests | `research/backtests/run_backtests.py` | implemented; last outputs 2026-11-16 | none (deterministic reruns verified by md5 in HANDOFF) [S] | `research/findings/backtests-2026-11-16.md` |
| Signal laboratory | `research/signal_lab/lab.py` | implemented; last full run 2026-11-16, partial 2026-11-18 | none | `research/findings/signal-lab-*` |
| Data-source registry | `docs/data-source-registry.md` | maintained | — | 51 sources probed 2026-11-16 [S] |
| Opportunity lifecycle engine | `engine/leads/lifecycles.py` → `web/data/lifecycles.json` | operational | none | 17 lifecycles, 133 service slots; 5 are events (block party, street festival, park wedding, fundraiser/fair, grand opening) [M] |
| Construction and real-estate intelligence | `engine/leads/snapshot.py` | operational | none | 7,528 leads in the snapshot [M] |
| Commercial opportunities | snapshot `commercial` (H26, H29, H33) | operational | none | `/commercial`, `/pilots` |
| Event discovery and recurring-event prediction | `engine/leads/events.py`, `event_board.py`, `event_scan.py` | board operational (weekly); daily scanner **was not producing digests** until the gate fix in this branch | 37 Python tests cover the scanner path | 92 upcoming + 2,919 predicted board events [M]; §4.2 |
| Contact enrichment | `engine/enrich/{contacts,names,web}.py` | operational | none | 28.4% of prospects with a suggestion on 2026-11-13 data [S] |
| Website cache and parallel crawl | `engine/enrich/web.py` (ThreadPoolExecutor, 30-day cache, robots.txt) | operational | none | [S] |
| Resumable downloads | `engine/collect/socrata.py` (atomic page files) | operational | none | permits export resumes per 200k-row page [M] |
| HTTP retries and backoff | `engine/collect/http.py` | operational; now counted per host | 2 tests | §4.2 |
| Brokerage CRM, partners, budget/quote/fee | `web/migrations/006_deals.sql`, `web/src/lib/deals.ts`, `deal-actions.ts` | operational | none in repo | [S] |
| Workspace-specific data | `workspace` table, `owner_id` scoping | operational | none in repo | [S] |
| AI assistant with read-only tools | `web/src/lib/assistant.ts`, `assistant-tools.ts` | operational (needs `ANTHROPIC_API_KEY`) | tool-result fitting tests | 13 tools [M] |
| Deterministic quick answers | `quickAnswer()` | operational, no key needed | none | answered on a production build [M] |
| Parallel AI tool execution | `Promise.all` over tool calls | operational | none | [S] |
| Request/LLM/stage metrics | `engine/collect/http.py`, `event_extract.py`, `event_scan.py` | new (this branch) | 5 tests | `data/metrics/event-scan-<date>.json` |
| CI on pull requests | `.github/workflows/ci.yml` | new (this branch) | — | ran locally end to end [M] |

**Not present** (directive asks for them; nothing in the repo yet): vendor offerings and price schedules, quote versioning, package generation, purchasing-intent classifier beyond regex `INTENT_RE`, canonical event identity across sources, entity resolution beyond name normalization, evaluation datasets, model routing, dollar budgets, observability beyond logs.

## 3. Architecture and dependency map

```mermaid
flowchart LR
  subgraph Sources
    S1[Chicago / Cook / Illinois Socrata]
    S2[NOAA, SWDI, HMDA, Overture S3, City Clerk]
    S3[Tourism RSS, DCASE, Park District]
    S4[Eventbrite city pages, optional Firecrawl/Tavily/SerpApi/Apify]
    S5[Team FB/IG/TikTok sessions - local Mac only]
  end
  S1 & S2 -->|weekly sync, page files| R[(data/raw - gitignored)]
  R -->|warehouse build| W[(data/warehouse.duckdb)]
  W -->|engine.leads.* , engine.enrich.*| J[web/data/*.json - in git, 14.6 MB]
  S3 & S4 & S5 -->|daily event_scan| J
  J -->|parsed once per process| APP[Next.js app]
  PG[(Postgres via DATABASE_URL / in-memory PGlite)] <--> APP
  APP -->|tool calls, read-only| LLM[Anthropic Messages API]
  GHA[GitHub Actions: daily public scan, CI] --> J
```

**Runtime dependencies.** Python: `duckdb` 2.0.0 (warehouse only), stdlib `urllib`; optional `playwright` (sessions, public-page fallback) and `psycopg` (direct upsert). Web: Next.js 16.4.6, React 19.3, `pg` 8, PGlite 0.5, Base UI/shadcn, Tailwind 4; dev: TypeScript 5, ESLint 9, `tsx` 4.20.6 (new, for unit tests). External: Socrata portals, Cook County, NOAA/NCEI, CFPB, Overture on S3, Anthropic, optional providers listed in `docs/21`.

**Where data lives.**

| Store | Contents | Size / count |
| --- | --- | --- |
| `data/raw/` (gitignored) | raw CSV/Parquet pages per source | permits alone 442.9 MB [M] |
| `data/warehouse.duckdb` (gitignored) | ~40 normalized tables | [U] on this VM |
| `web/data/*.json` (**tracked in a public repo**) | snapshot, events, event board, contacts, prospects, scanner output | 14.6 MB; `snapshot.json` 10.89 MB [M] |
| Postgres (production) / PGlite (local, in-memory) | workspaces, lead statuses and events, prospect pipeline, deals, partners, replies, event-lead reviews, assistant usage | migrations 001–010 |
| `data/private/` (gitignored) | block-party host lists, repeat vendors | [S] |

**Technical debt and limits found.**

1. **Data shipped in git.** Leads, owners and event hosts are JSON files committed to a now-public repository and loaded into every server process (§6, §4.3).
2. **Thin tests.** 37 Python unit tests, 17% statement coverage of `engine/` (28 of 54 modules at 0% before this branch); the web app had no tests until the 7 added here; the 500+ browser checks in HANDOFF live in `/tmp` on old VMs and cannot be rerun.
3. **No CI before this branch.** Both fork PRs merged 1–6 minutes after opening [M].
4. **Full re-download every week.** `refresh-data.sh` deletes 25 raw dataset directories before `sync`.
5. **Deep-offset paging.** Socrata pages are requested by `$offset`; the permits page at offset 400,000 took 157 s against 27 s for the first page [M].
6. **Monolithic build.** `warehouse build` rebuilt every table and recorded no per-step timing, so nothing downstream could be skipped when inputs were unchanged. *Addressed by X8 (2026-11-30):* per-step fingerprints and metrics; a no-change rerun takes 0.45 s against 27.4 s [M].
7. **Event store never forgets.** 72 of 367 stored scanner leads are dated in the past and 80 were not seen in the latest run, yet all stay in the shipped snapshot [M].
8. **Silent fallbacks.** Without `DATABASE_URL` the server uses in-memory PGlite and the review JSON on local disk; nothing warns on a published host.
9. **Single-owner assumptions.** Tenant isolation is `owner_id` filters in application code; no row-level security, no isolation tests.

## 4. Engineering baseline

### 4.1 Architecture and functionality

Covered by §2–3. Key counts at the start of this branch [M]: 302 tracked files; Python 61 files / 25,305 lines (engine 16,574, research 8,292, tests 439); TypeScript 150 files / 20,947 lines; 9 SQL migrations; 22 numbered docs plus the source registry, decision log, feature roadmap and HANDOFF.

### 4.2 Collection and data processing

**Daily event scan, public-only, no LLM (2026-11-28, run of this branch's code)** [M]:

| Metric | Value |
| --- | --- |
| Wall time | 11.95 s |
| HTTP | 24 requests, 20 ok, 0 retries, 4 failed (AllEvents probe URLs), 3.96 MB |
| Largest host | `www.eventbrite.com`: 4 requests, 3.06 MB (77% of bytes), 5.97 s |
| Stage times | Park District 0.64 s, DCASE 0.39 s, tourism RSS 1.81 s, listings 7.58 s, extract/score/dedup 1.51 s, merge/write 0.02 s |
| Pipeline | 313 raw → 0 outside regions → 3 outside the 120-day window → 310 extracted → 23 fuzzy duplicates merged → 287 kept |
| Change vs the 2026-11-25 snapshot | 181 previous → 367 stored; 186 new; 0 changed content |
| Data quality | 121 of 121 Eventbrite leads have no date or venue although each city page embeds JSON-LD `startDate` and `location`; 72 stored leads (20%) are past-dated; 80 were not seen in this run |
| Scheduled production | 6 of 6 GitHub runs (2026-11-26 to 28) started 7–9 h late and skipped; **0 digests since merge** (fixed in this branch) |

**Permits export (`ydr8-5enu`) with the project's own collector** [M]: 5 pages, 854,069 rows, 442.9 MB, 348 s. Page times 27 s, 28 s, **157 s** (offset 400,000), 65 s, 71 s.

**`permit_parties` build** (the directive's 15-branch `UNION ALL` hypothesis) [M]:

| Variant | CSV scans in EXPLAIN ANALYZE | Median of 3 (full export) | Rows | Same rows as current |
| --- | --- | --- | --- | --- |
| Current: 15 SELECTs over `read_csv` | 15 | 5.86 s | 2,959,988 | — |
| Stage CSV once, then 15 SELECTs | 0 (15 table scans) | 1.65 s | 2,959,988 | yes |
| `UNPIVOT`, one scan | 1 | 1.63 s | 2,959,988 | yes |
| List index × `range(1,16)`, one scan | 1 | 1.51 s | 2,959,988 | yes |

Peak memory is noisy: in isolated single runs the one-scan variants peaked at 0.77–0.86 GB and the old 15-scan query at 3.4–3.5 GB, but some batch runs of one-scan variants also peaked near 3.8–3.9 GB, so the reliable result is the time, with memory no worse. The list-index variant is now the build (`permit_parties_sql`), pinned by `tests/test_warehouse_sql.py`; `python -m research.bench.permit_parties` reproduces the table (1.53 s vs 5.90 s on the rerun, `research/findings/bench-permit-parties-2026-11-28.json`). The redundant scans were real and SQL restructuring removed ~75% of this step; Rust is not justified here. The step is one of ~40 tables; the share of the whole build is [U] until build timings exist (HANDOFF quotes ~30 s for a full build [S]).

**Other collection metrics:** full weekly sync duration, volumes per source and retry rates [U] (only permits re-measured). Contact enrichment: ~1.5 min cold, $0 (free sources) [S]; accuracy is match coverage, not verified correctness [S].

### 4.3 Application performance

| Metric | Value |
| --- | --- |
| `snapshot.json` read + `JSON.parse` | 10.89 MB, median 61.7 ms, +40.3 MB heap [M] |
| All `web/data/*.json` | 14.62 MB; event board 1.80 MB (8.3 ms), contacts 0.53 MB [M] |
| Production server (`next start`, PGlite) first request | 1,496 ms (PGlite boot + migrations + snapshot) [M] |
| Warm requests, 9 main routes | median 14–58 ms, max 59 ms [M] |
| HTML per page | 91 KB (`/deals`) to 1,063 KB (`/commercial`); `/events?tab=scanner` 842 KB [M] |
| Server RSS after those routes | 655 MB [M] |
| Production build | 7.7 s with a warm `.next` cache; ~13 s on the 2026-11-25 run [M] |

Snapshot conclusion: the 62 ms parse is paid once per process and is not a bottleneck; the RSC payloads (up to 1 MB of HTML per page) and 655 MB RSS are the first things that would hurt as data grows. The stronger reason to move data out of the JSON files is privacy and deploy coupling (§6), not speed.

### 4.4 AI intelligence

| Metric | Value |
| --- | --- |
| Tool definitions | 13 tools, 6,928 chars [M] |
| System prompt (porch workspace) | 5,076 chars [M] |
| Request body, round 0 / round 1 of a two-tool question | 12,184 / 16,792 chars; the 12,004-char prefix is re-sent every round [M] |
| Rounds per question | up to 7 (6 tool rounds + forced answer), `max_tokens` 2,000 [S] |
| Tokens per question | ≈3,000 prefix tokens per round at ~4 chars/token [E]; real counts [U] until metering accumulates |
| Tool result sizes (15 representative calls at schema maximums) | 123 to 13,034 chars; none reached the 30,000-char cut [M] |
| Cost per successful task, answer accuracy, failure rate | [U]: no usage was recorded before migration 010; no evaluation set exists |
| Event extraction | off in GitHub Actions (`--no-llm`); local runs unmeasured [U]; tokens and parse success are now in run metrics |
| Classification precision/recall | [U]: no labeled data; `INTENT_RE` regex only |

### 4.5 Development environment

| Metric | Value |
| --- | --- |
| Commits on `main` | 91 in 11 days (2026-11-14 to 25) [M] |
| Review time | fork PRs merged 1 min (#2) and 6 min (#1) after opening [M] |
| Python unit tests | 37, 0.08 s; coverage 17% of `engine/` (12% before this branch) [M] |
| Web unit tests | 7 (new); lint + typecheck + build all pass [M] |
| Cursor cost, tokens per task, context consumption, correction cycles | [U] not observable from the repo or VM |
| Repeated exploration | every session starts from `docs/HANDOFF.md` (~180 lines) plus ad-hoc search [S]; the new `.cursor/rules` load a short core and defer the rest |
| Regressions caught | the scanner's exact-hour gate shipped without a test that modelled delayed schedules; found here by reading run logs [M] |

### 4.6 Business outcomes

All [U] from this environment: deals, lead statuses, quotes and fees live in the production Postgres. `docs/16` (2026-11-17) recorded no paying customer and no recorded outcome [S, may be stale]. Getting a baseline needs the founder's `/export/deals` and `/export/leads` CSVs or read-only reporting access (question Q4 in `28-roadmap-v2.md`).

## 5. Missing metrics and instrumentation plan

| Metric | Before | Instrument | Status |
| --- | --- | --- | --- |
| HTTP requests, retries, failures, bytes, seconds per host | none | `record_request` in `http.get_bytes`, `robots_allowed`, provider POSTs | **done**; `clerk`, `archive`, `hfsrb`, `enrich/web`, `reddit` still call `urlopen` directly (to do) |
| Event-scan stage timings, drops, new/changed | none | `data/metrics/event-scan-<date>.json` | **done** |
| LLM tokens, parse success (scanner) | none | `event_extract.llm_stats()` | **done** |
| Assistant tokens, rounds, tool calls, result size, latency, outcome | count only | `assistant_usage` columns (migration 010) | **done** |
| Warehouse sync per dataset (pages, bytes, seconds) and build per table (rows, seconds) | page log lines only | `data/metrics/warehouse-sync-<time>.json`, `warehouse-build-<time>.json` | **done** (X8) |
| Weekly refresh per step | none | `data/metrics/app-data-<time>.json` for snapshot, events, lifecycles (ran/skipped, seconds, output sizes) | partly done (X8); pest, buyers, prospects, contacts untimed |
| Route latency and snapshot load in production | none | one structured log line per request, later OpenTelemetry | to do |
| Dollar cost | none | price table with verification date (`24-research-registry.md` §5) × recorded tokens | to do |
| Business funnel per source, founder hours per deal | funnel exists on `/deals`; hours missing | export weekly; add `founder_minutes` to deals (X15) | to do |
| Coverage trend | none | coverage job in CI | to do |

## 6. Security and reliability assessment

| # | Severity | Finding | Evidence | Status |
| --- | --- | --- | --- | --- |
| 1 | **Critical** | The fork `CEOmarabha/brickline` is **public** (GitHub API `visibility: public`). Tracked files expose private individuals: 2,724 block-party hosts' names (2,720 with mailing addresses) in `web/data/event-board.json`; 3,094 individual property owners' names with mailing addresses (6,536 owner names overall, 2,424 buyer names) in `web/data/snapshot.json`; plus the sales playbook and pricing. These are public records, but D-027 allowed shipping them only because "the app stays private". | [M] counts from the tracked JSON | **Open — owner action** (agent cannot: its GitHub token has no admin rights and GitHub access here is read-only). Checked 2026-11-29: the upstream `ima-rsn/brickline` is **also public** and serves the same `snapshot.json` and `event-board.json` (identical sizes at `96ac5e1`), and GitHub does not let a fork change visibility by itself. Steps: (1) merge open PRs, because leaving the fork network drops the fork's pull requests; (2) on `CEOmarabha/brickline`, Settings → Danger Zone → **Leave fork network** (allowed for a public fork under 1 GB with no child forks; this one is ~4.7 MB with none), then **Change visibility → Private**; (3) the owner of `ima-rsn` makes `ima-rsn/brickline` private or deletes it, since commits in a fork network stay reachable from the upstream. Purging history is a separate force-push decision. Longer term, move person-level rows out of git (X20). |
| 2 | High (latent) | A production build served without `CURSOR_APP_ID`/`VERCEL` signed every visitor in as the simulated admin (`cursor/identity.ts` dev path). | reproduced with `next start` [M] | **Fixed** (`6775243`): refused in production unless `BRICKLINE_ALLOW_SIMULATED_VIEWER=1`; verified anonymous view and 401 from the assistant. |
| 3 | Medium | Assistant hourly limit was count-then-insert. | Postgres 16, 120 concurrent requests, limit 60: old admitted 120/120 in 5 of 5 trials; new admitted 60/60 in 5 of 5 [M] | **Fixed** (`ec2f45a`), clock-hour window via one upsert. |
| 4 | Medium | Without `DATABASE_URL`, a published server silently uses in-memory PGlite and local-disk review JSON: every save is lost on restart. | `web/src/lib/db.ts`, `event-lead-reviews-file.ts` [S] | **Open; now visible.** The live app `brickline-83d7` is a *private* app published from khaled's Cursor account, so neither this agent nor Omar's account can open it, and nothing in the repo declares a database for it: whether it has one is still [U]. Since 2026-11-29 every build reports it: Settings shows "Where your changes are saved" (database vs temporary) and a published server without `DATABASE_URL` logs an error on its first query. Fail closed (X17) once the owner confirms. |
| 5 | Medium | Tool results were cut with `slice(0, 30000)`, sending broken JSON with no notice. Not triggered at today's schema limits (max 13,034 chars). | [M] | **Fixed** (`ec2f45a`): lists halved into valid JSON with omission metadata. |
| 6 | Medium | No dollar budget: up to 7 calls × 2,000 output tokens per request, 60 requests/hour/owner. | [S] | Metering landed; a dollar cap needs a dated price table (X13). |
| 7 | Medium | Daily scanner silently produced nothing for three days while reporting success. | run logs [M] | **Fixed** (`5b5f46f`); add an alert when no digest is newer than 30 hours (X9). |
| 8 | Low–Medium | Tenant isolation is application code only; no automated isolation or auth tests in the repo. | [S] | Open (X18). |
| 9 | Low | Prompt injection: tools are read-only, the system prompt treats tool text as data, contacts are stripped; scanner LLM output is whitelisted. Residual risk is a misleading answer, not an action. | [S] | Keep tools read-only; add injection cases to BricklineBench B-SEC. |
| 10 | Low | Secrets: regex scan of tracked files and full history for Anthropic, Google, GitHub, Slack keys, private keys and Postgres URLs with passwords found none. Session cookies stay in gitignored `secrets/`; GitHub Actions is public-only. | [M] | No action; the scan is pattern-based, not exhaustive. |
| 11 | Policy | Authenticated social collection (D-029) conflicts with Meta's terms ("regardless of whether ... logged-in", `docs/18`). The directive forbids bypassing source restrictions. | [S] | Decided 2026-11-29: Omar keeps it with the risk accepted (D-032); local only, throttled, team accounts, never in CI. |

Simulated-identity note for local testing: production builds now need `BRICKLINE_ALLOW_SIMULATED_VIEWER=1` to act as the dev viewer (`next start` on a laptop, browser suites). `npm run dev` is unaffected.
