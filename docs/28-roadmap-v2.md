# 28 — Directive V2 roadmap: experiments, dependencies, open questions

*v1, 2026-11-28. Ordered by dependency and evidence, not by calendar. Experiment ids (X…) are used across `docs/22`–`29`. Costs are described as the components touched and the maintenance they add.*

## 1. Status at a glance

| Id | Experiment | Workstream | Status |
| --- | --- | --- | --- |
| X0 | CI on every pull request | A | **done** (`c2ccaac`) |
| X1 | Make the repository private; decide on history purge | A, security | **owner action**: leave the fork network, then make private; `ima-rsn/brickline` needs its owner (`docs/22` §6 #1) |
| X2 | Refuse the simulated viewer in production builds | A, security | **done** (`6775243`) |
| X3 | Atomic assistant limit + per-request metering | A, security | **done** (`ec2f45a`) |
| X4 | Valid-JSON tool results with omission metadata | A | **done** (`ec2f45a`) |
| X5 | Single-pass `permit_parties` | A | **done** (`44f1143`) |
| X6 | Request, LLM and stage metrics | A | **done** (`def38fe`) |
| X7 | Socrata keyset paging and incremental sync | A | next |
| X8 | Warehouse sync/build metrics; skip unchanged steps | A | in review (built 2026-11-30; no-change rerun 1.6% of a full build) |
| X9 | Event-store hygiene + digest freshness alert | B | in review (gate fix done in `5b5f46f`) |
| X10 | Structured event metadata (JSON-LD, iCal) | B | built (2026-11-29) |
| X11 | Purchasing-intent rules fix + B-INT seed set | B | next |
| X12 | Canonical event identity across sources | B | after X10, X11 |
| X13 | Assistant prompt caching and dollar caps | A | after ~30 metered requests |
| X14 | Model cascade for event extraction | B | after X11, X23 |
| X15 | Vendor offerings, prices, intake, three packages, quotes | C | after X1 |
| X17 | Fail closed without a database on a published host | A, security | after Q3 |
| X18 | Auth and tenant-isolation tests in the repo | A, security | next |
| X19 | Cloudflare security-audit skill run | A, security | after X1, X18 |
| X20 | Person-level data out of git; partition the snapshot | A | after X1 |
| X21 | Cross-industry joins (openings→events, duplicates, sale→dumpster) | D | after X8 |
| X22 | Opportunity router v0 | D | after X11, X15 |
| X23 | Inference gateway and model benchmark | A | after X11 |
| X24 | Per-booking agreements at 10% with 5 event vendors (RaaS, `docs/29`) | C | after Q15, Q16 (fees decided: Q13/Q14) |
| X25 | Per-won-job fee in the porch referral test, verified by permits | C, D | after X8 |
| X26 | Per-new-account fee for sign shops or cleaning on the H33 list | C | after Q13 |
| X27 | Result ledger + monthly public-record verification job | C, D | after X15, X21 |

## 2. Experiments

Each block: existing implementation · problem · evidence · expected benefit · dependencies · cost · security · success criteria · testing · rollback · what it unlocks.

### Done in this branch

**X0 — CI.** *Existing:* no workflow tested PRs. *Problem:* regressions merge unseen. *Evidence:* both fork PRs merged within 1–6 minutes; the scanner gate bug shipped. *Benefit:* every PR runs ruff, 37 Python tests, web lint, 7 web tests, build, typecheck. *Depends:* none. *Cost:* one workflow file; ~2–3 min of free Actions time per PR [E]. *Security:* `contents: read`, no secrets. *Success:* required check on `main`. *Test:* the same sequence passed locally. *Rollback:* delete the workflow. *Unlocks:* B-suite gates in CI.

**X2 — Simulated viewer refused in production builds.** *Existing:* `cursor/identity.ts` returns a dev viewer whenever `CURSOR_APP_ID` and `VERCEL` are absent. *Problem:* self-hosting meant everyone was the admin. *Evidence:* reproduced with `next start`. *Benefit:* closes a full auth bypass off-platform. *Depends:* none. *Cost:* one guard in `viewerId()`; local production tests need `BRICKLINE_ALLOW_SIMULATED_VIEWER=1`. *Security:* fail closed. *Success:* anonymous view + 401 without the flag (verified). *Test:* unit tests + manual `next start`. *Rollback:* revert the guard. *Unlocks:* hosting outside Cursor.

**X3 — Atomic limit and metering.** *Existing:* count-then-insert; usage rows without content. *Problem:* bursts bypass the limit; no cost data. *Evidence:* 120 of 120 concurrent requests admitted at limit 60 (5 trials); new: 60 of 120. *Benefit:* enforced limit; tokens, rounds, tool calls, latency per request. *Depends:* migration 010. *Cost:* one table, ten columns, two queries per AI request. *Security:* bounded spend. *Success:* rows appear in production `assistant_usage` with token counts. *Test:* `bench-rate-limit-race.mjs`; end-to-end on Postgres 16 and PGlite. *Rollback:* revert code; the columns are additive and harmless. *Unlocks:* X13 dollar caps, B-AI cost baselines.

**X4 — Tool results.** *Existing:* `JSON.stringify(...).slice(0, 30000)`. *Problem:* broken JSON, silent loss. *Evidence:* max observed 13,034 chars, so latent. *Benefit:* valid JSON with `lists_shortened` metadata if it ever triggers. *Cost:* 50 lines + 4 tests. *Rollback:* revert. *Unlocks:* larger tools, pagination.

**X5 — `permit_parties`.** *Existing:* 15 SELECTs over the CSVs. *Evidence:* 15 READ_CSV operators; 5.86 s → 1.51 s on 854,069 permits, identical rows. *Benefit:* ~4.4 s off every build. *Cost:* one SQL function + equivalence test. *Rollback:* revert. *Unlocks:* the same pattern for other wide-to-long reshapes; evidence that SQL beats a Rust rewrite here.

**X6 — Metrics.** *Existing:* print lines. *Benefit:* `data/metrics/event-scan-<date>.json` with per-host requests and stage times. *Cost:* counters in the shared fetch path. *Unlocks:* B-COL, X7–X10 comparisons.

### Next

**X7 — Keyset paging and incremental sync.**
- *Existing:* `export_csv` pages by `$offset`; `refresh-data.sh` deletes 25 raw dataset folders weekly.
- *Problem:* deep offsets are slow; everything re-downloads.
- *Evidence:* permits page at offset 400,000 took 157 s vs 27 s; HANDOFF records 311 pages past 800,000 taking 10+ minutes [S].
- *Benefit:* flat page times; weekly refresh downloads only changed rows [H until measured].
- *Depends:* X8 metrics to prove it.
- *Cost:* `export_csv` gains `$where=:id > last_id` paging; an incremental mode using `:updated_at` per dataset with a periodic full reconciliation; a state file of last ids/timestamps.
- *Security:* none new.
- *Success:* same row set as a full export (EXCEPT ALL both ways) on permits; ≥ 50% less weekly download volume; no page slower than 2× the first.
- *Test:* B-REC + B-XFM equality on permits and violations.
- *Rollback:* flag back to offset paging and full delete.
- *Unlocks:* daily warehouse refresh, fresher leads.

**X8 — Warehouse metrics and skipping unchanged work.**
- *Existing:* `build` rebuilds ~40 tables; no timings.
- *Problem:* full build cost unknown; downstream JSON regenerated even when inputs did not change.
- *Evidence:* build duration [U]; HANDOFF says ~30 s [S].
- *Benefit:* per-table seconds/rows; input fingerprints (page hashes) let `snapshot`, `events`, `lifecycles` skip when unchanged.
- *Cost:* a step timer in `build`, a manifest of input hashes.
- *Success:* metrics file per run; a no-change rerun finishes in < 10% of a full build.
- *Test:* run twice; byte-identical outputs (the lab's md5 rule).
- *Rollback:* ignore the manifest (`--force`, or delete `data/build-manifest.json`).
- *Unlocks:* X21, cost per refresh.
- *Built (2026-11-30):* `warehouse sync` writes `data/metrics/warehouse-sync-<time>.json` (per source seconds, HTTP requests/bytes/retries, files and bytes on disk; per downloaded Socrata page its offset, rows, bytes, seconds; written even when a source fails). `warehouse build` is 31 named steps, each fingerprinted by its SQL, the md5 of every input file and the DuckDB version; it writes `warehouse-build-<time>.json` (status `unchanged`/`partial`/`full`/`forced`, per table built/reused, seconds, rows, input files and bytes). Unchanged steps are reused from a copy of the previous file; nothing changed leaves the warehouse untouched. `python -m engine.pipeline snapshot events lifecycles` reruns a step only when its warehouse fingerprint, engine source files, declared inputs or env changed, or an output was edited; `refresh-data.sh --force` rebuilds everything. Metrics hold only times, counts and sizes.
- *Measured (2026-11-30, this VM, full download of all sources, 2.07 GB raw):* build on `main` 24.4 s; first build with manifest 27.4 s (includes 2.9 s hashing 224 files); no-change rerun 0.45 s (1.6%); identical re-download of two datasets 0.51 s (unchanged); one changed page 1.1 s (partial); `--force` 24.4 s. `snapshot`+`events`+`lifecycles` 38.5 s on `main`, 42.0 s first run, 0.23 s no-change rerun (0.5%). All 31 tables equal `main`'s build (EXCEPT ALL both ways) after full, partial and forced builds; `snapshot.json`, `events.json`, `lifecycles.json` and the lifecycles finding are md5-identical to `main` across two runs each. Sync was not timed end to end: the CDOT dataset `pubx-yq2d` returned HTTP 503 twice and the download ran in three parts (sr311 alone 1,634 s; CDOT dumpsters 782 s) [M].

**X9 — Event-store hygiene and freshness alert.**
- *Existing:* merge keeps every item forever; the gate bug produced no digest for 3 days.
- *Problem:* stale leads; silent outages.
- *Evidence:* 72 of 367 stored leads past-dated, 80 not seen; 6 skipped runs reported success.
- *Benefit:* the shipped list holds only upcoming, recently seen events; an alert when the newest digest is older than 30 hours.
- *Cost:* filter in `write_json`/`write_digest` (history kept in state); a workflow step that fails when the digest is stale.
- *Success:* 0 past-dated items shipped; a stale digest turns the workflow red.
- *Test:* unit tests with fixed dates.
- *Rollback:* revert the filter.
- *Unlocks:* trustworthy digest, cancellation detection (X12).

**X10 — Structured event metadata.** See `docs/25` §7. *Evidence:* 121 of 121 Eventbrite items undated while the page embeds JSON-LD `startDate`/`location`; 0 of 287 items name an organizer. *Cost:* a JSON-LD/iCal parser shared by all calendar sources; a seed list of ~25 calendars with robots checks. *Success:* ≥ 90% dated, ≥ 98% date accuracy on 50 checked, +≤ 3 s scan. *Rollback:* fall back to URL titles. *Unlocks:* organizer reachability, canonical identity, months-ahead discovery. *Status 2026-11-29:* built; results in `docs/25` §7. Seed calendars meet the dated target; Eventbrite reaches 85.6% dated, below the target, and its terms are Restricted pending Omar.

**X11 — Purchasing intent.** *Existing:* `INTENT_RE` and vendor hints. *Evidence:* 67 of 287 flagged, false positives in the sample ("Tree Lighting" → lighting; "Venue Rental" → venue). *Benefit:* a measured classifier and the 8-level taxonomy (`docs/25` §3). *Depends:* X1 before committing labels with names; founder labeling time (Q7). *Cost:* rule fixes; ~300 labeled items; B-INT harness. *Success:* precision of level 1–3 ≥ 0.8 on the test split; false-positive "needs" on permits ≈ 0. *Test:* B-INT, time-split held-out set. *Rollback:* keep the old flag beside the new level. *Unlocks:* X14, X22, intent scores in the digest.

**X12 — Canonical events.** `docs/25` §6. *Depends:* X10, X11. *Success:* B-ER precision ≥ 0.95 for auto-merges; rescheduled and cancelled flags on fixtures. *Unlocks:* event lifecycle tracking per need, recurring series across sources.

**X13 — Assistant prompt caching and dollar caps.** *Existing:* 12,004-char system+tools prefix re-sent every round. *Depends:* X3 data (~30 real requests for a baseline). *Cost:* `cache_control` on the stable prefix; a dated price table; a per-owner daily dollar cap. *Success:* lower input cost per answered question at equal B-AI correctness. *Rollback:* remove cache markers. *Unlocks:* routing cheaper models for simple questions.

**X14 — Model cascade for extraction.** *Depends:* X11, X23. *Success:* B-INT/B-EVT within margin at lower $ per 1k items. *Security:* S0 data only in free pools.

**X15 — Vendor and pricing system.** `docs/26`. *Depends:* X1 (S2 data must never land in a public repo, even by accident). *Cost:* one additive migration, partner offering UI, intake form, a pure package generator, quote versions. *Success:* three packages in < 200 ms, every number traceable, sent quotes immutable. *Test:* B-PRICE golden quotes and property tests; B-PKG exhaustive comparisons. *Rollback:* tables are additive; hide the UI. *Unlocks:* brokerage at scale, router inputs, pricing data as a product.

**X17 — Fail closed without a database.** *Problem:* silent in-memory storage on a published host. *Depends:* Q3. *Success:* a published build without `DATABASE_URL` refuses to start or shows a blocking error. *Rollback:* env flag.

**X18 — Auth and isolation tests.** *Existing:* browser suites in `/tmp` on old VMs. *Cost:* API-level tests for every server action and export route: signed-out → refused; owner A cannot read or write B's rows. *Success:* tests in CI. *Unlocks:* client logins (`docs/16` gate).

**X19 — Security audit run.** Cloudflare `security-audit` skill, source-only on a networked VM; findings into `research/findings/security-<date>/`. *Depends:* X1, X18.

**X20 — Data out of git.** *Existing:* 14.6 MB JSON in git, loaded per process. *Evidence:* privacy exposure (`docs/22` §6 #1); parse cost is small (62 ms). *Cost:* person-level fields move to Postgres or a private object store; the snapshot keeps aggregates and ids; the app joins at request time. *Success:* no private person's name in tracked files; same pages render. *Unlocks:* client logins, multi-tenant SaaS, smaller deploys.

**X21 — Cross-industry joins.** `docs/27` §4. *Depends:* X8. *Success:* measured shares for openings→events and sale→dumpster; one timeline per address in the app.

**X22 — Router v0.** `docs/27` §5. *Depends:* X11, X15. *Success:* every opportunity has a logged route; after ~30 decided deals, profit per founder hour by route.

**X24–X27 — Results as a Service.** Defined in `docs/29` §8 with success criteria and dependencies. *Existing:* deal fee fields, won job values, reference codes, permit parties in the warehouse. *Evidence:* 97–100% of permits since 2024 name a non-owner contractor. *Cost:* agreement template (counsel), three additive tables, a monthly warehouse match. *Security:* S2 data, Postgres only. *Rollback:* flat planning or referral fees. *Unlocks:* pricing on results, leakage detection, case studies with verified wins.

**X23 — Gateway and model benchmark.** `docs/24` §2. Direct API vs LiteLLM vs OmniRoute on B-INT and B-EVT; free pools only on S0. *Success:* a registry entry per model with measured quality, $ per 1k items, latency, terms check date.

## 3. Dependency graph

```mermaid
flowchart TD
  X1[X1 private repo] --> X15[X15 vendor & pricing]
  X1 --> X11[X11 intent + labels]
  X1 --> X20[X20 data out of git]
  X1 --> X19[X19 security audit]
  X18[X18 auth tests] --> X19
  X6[X6 metrics] --> X7[X7 keyset + incremental]
  X6 --> X8[X8 build metrics] --> X21[X21 cross-industry]
  X8 --> X7
  X10[X10 JSON-LD] --> X12[X12 canonical events]
  X11 --> X12
  X11 --> X23[X23 model bench] --> X14[X14 cascade]
  X11 --> X14
  X3[X3 metering] --> X13[X13 caching + $ caps]
  X11 --> X22[X22 router]
  X15 --> X22
  X9[X9 store hygiene]
  Q3{Q3 live DB?} --> X17[X17 fail closed]
  X15 --> X27[X27 result ledger]
  X21 --> X27
  X8 --> X25[X25 porch per-won-job]
  Q15{Q15 counsel, signing entity} --> X24[X24 vendor per-booking]
  Q13{Q13 list-buyer fee} --> X26[X26 list per-account]
```

## 4. Recommended immediate work package

1. **Owner (minutes):** merge open PRs, then on `CEOmarabha/brickline` use **Leave fork network** and **Change visibility → Private**; ask the owner of `ima-rsn` to make `ima-rsn/brickline` private (Q2). Confirm whether the live app has a database (Q3) and send the deals export (Q4).
2. **Next PR (engine):** X9 store hygiene + freshness alert, X10 Eventbrite JSON-LD, X11 rule fixes for the measured false positives. Small, deterministic, testable, and they fix what the founder sees every morning.
3. **Following PR (warehouse):** X8 build metrics, then X7 keyset paging on permits with an equality check.
4. **Then:** X18 auth/isolation tests, X17 once Q3 is answered, X15 step 1 (vendor and price tables + partner offering form).

## 5. Open questions (need a founder answer)

| # | Question | Why it matters | Answer (2026-11-29) |
| --- | --- | --- | --- |
| Q1 | Authenticated Facebook/Instagram/TikTok collection (D-029) conflicts with Meta's terms and with this directive's "do not bypass source restrictions". Pause it, keep it as a founder-run local tool, or replace it with a licensed provider or manual review? | D-032 records the policy. | **Keep, risk accepted** (Omar). Local only, throttled, team accounts, never in CI. |
| Q2 | Make the repository private now? Purge the person-level files from git history (force push)? | `docs/22` §6 #1. | **Yes to private.** The agent cannot change visibility (no admin rights; GitHub access is read-only), and a fork cannot change visibility on its own. Owner steps are in `docs/22` §6 #1; `ima-rsn/brickline` is public too and needs its owner. History purge not decided. |
| Q3 | Does the published app have `DATABASE_URL` set (Postgres), or has it been running on in-memory PGlite? | X17; if PGlite, every save has been lost on restart. | **Unknown.** `brickline-83d7` is a private app on khaled's Cursor account, so it cannot be opened from Omar's account or this agent, and the repo declares no database for it. Settings now shows "Where your changes are saved" after the next publish; or test once: change a setting, republish, see if it stays. |
| Q4 | Export `/export/deals` and lead statuses so business baselines exist (deals found, contacted, quoted, booked, fees, hours). | `docs/22` §4.6 is all unknown. | **Agreed.** Needs the CSVs from whoever records deals: `/export/deals` and `/export/leads` on the app they use (the live app only opens for its owner). Keep the files out of git while the repo is public. |
| Q5 | Thresholds: minimum deal value for multi-service coordination; value of a founder hour. | Router v0, package economics. | — |
| Q6 | Fee models: keep `markup` disabled? Has counsel reviewed referral-fee disclosure? | `docs/26` §1. | **Markup stays disabled** (Omar's 10% + 10% decision: no markup reselling). Counsel review still open (Q15). |
| Q7 | Can the founder label ~300 items for B-INT? | X11 quality bar. | — |
| Q8 | Monthly dollar caps for paid LLMs and data providers. | X13, X23, social-listening quotes. | — |
| Q9 | Whose decisions do D-031–D-033 record on this fork (Omar), and is khaled's original repository still the upstream? | Decision log ownership. | — |
| Q10 | Exact URLs for "DSH Free Model", "Hallmark" and "Ponytail". | `docs/24` Hold rows. | — |
| Q11 | Can Cursor usage (cost, tokens per agent run) be exported from the dashboard? | Development baselines are [U] without it. | — |
| Q12 | Is the weekly refresh timer alive? The snapshot's data is through 2026-11-17. | Warehouse freshness. | — |
| Q13 | First RaaS fee to offer: event vendors % of booking or flat; contractors % of job or flat per won job? | X24–X26 pricing. | **Events: 10% + 10%** (Omar). Vendors pay 10% of each booking from a Brickline introduction; the client pays a separate 10% coordination and service fee. On $5,000 of vendor services the client pays $5,500 in total and Brickline earns $1,000. Both fees are disclosed to the client; clients contract with vendors directly; no markup (`docs/29` §5.1, D-034). Contractors and list buyers still open. |
| Q14 | Pure success fee, or a small fee per accepted introduction plus the success fee? | Cash timing (`docs/29` §5). | **Events: no per-introduction fee** (Omar); Brickline is paid only when a booking happens. Still to confirm: fee basis (tax, delivery, gratuity), when the client fee is due and whether it is refundable (`docs/29` §5.1). |
| Q15 | Who reviews the per-result agreement, and which legal entity signs with vendors? | Before the first signature. | — |
| Q16 | Which 5 event vendors and 2–3 contractors to approach first? | X24, X25. | — |
| Q17 | How does Brickline earn from markets recruiting booth sellers (`lead_type` `booth_recruitment`): fill booths with partner vendors, rent tents, tables and heaters to organizers, or skip them? | Whether X10's vendor-application sources are worth adding; X22 routing. | — |

**Assumptions made in these documents:** event services brokerage stays the first vertical; the three regions stay the geography; customers contract and pay vendors directly; one founder operates the app today, with multi-tenant use later; costs and quotas of providers are unknown until verified with a date.

**Where the directive's assumptions did not hold on evidence:** Rust is not needed for the permit-party step (SQL gave 3.9×); Code Mode should wait for measured rounds per question (13 tools, ≤ 7 rounds today); the snapshot's parse cost (62 ms) is not the reason to move it, privacy is; advertised free-token totals are not real capacity (OmniRoute's own card: ~90M real vs 11.3B); city permits cannot find new events early (round 6), so Event Radar leans on calendars, listings and partnerships; automated logged-in social collection conflicts with the directive's own rule against bypassing source restrictions.

## 6. What each improvement unlocks

| Improvement | Future capability |
| --- | --- |
| X1, X20 private data handling | client logins, selling intelligence subscriptions, vendor data without leak risk |
| X3, X13 metering and caps | model routing by cost, per-customer AI budgets, priced AI features |
| X6–X8 metrics and incremental sync | daily (not weekly) warehouse, cost per lead, source ROI |
| X9–X12 Event Radar core | months-ahead event discovery, recurring-series alerts for vendors, cancellation and reschedule tracking |
| X11, X14, X23 intent + cascade | cheap background classification at scale, explainable lead priority |
| X15 vendor and pricing | three-package quotes on a call, pricing intelligence as a product, vendor marketplace later |
| X18, X19 security | multi-tenant SaaS, partner access |
| X21, X22 relationships and routing | cross-sell across property, business and events; profit-per-hour routing |
