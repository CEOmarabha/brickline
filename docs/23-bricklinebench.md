# 23 — BricklineBench: reproducible engineering and intelligence evaluation

*v1, 2026-11-28 (Directive V2 §8). Extends the signal lab (`docs/13`, hypothesis tests on history) and the backtests (`research/backtests/`, validation of shipped signals) with benchmarks for engineering changes, AI workloads and business outcomes. Measured baselines are in `docs/22`; raw results in `research/findings/baseline-2026-11-28.json`.*

## 1. Rules

1. **Cost and quality together.** Every result records a quality metric and a cost metric (seconds, bytes, tokens, dollars, founder minutes). A change that saves cost while lowering useful intelligence beyond the suite's margin is rejected, however large the saving.
2. **Fixed inputs.** Each suite names a frozen dataset with a SHA-256, its provenance and its permission status. Live sources are measured, but never as the only evidence for a change.
3. **Held-out evaluation.** Labeled suites split by time: examples first seen before the split date are dev, after it are test. Prompts, rules and thresholds are tuned on dev only.
4. **Independent acceptance criteria.** Criteria are written before the run. For deterministic transforms the bar is exact row equality; for classifiers it is a non-inferiority margin.
5. **One change at a time.** Champion vs one challenger; combinations only after each part passes on its own.
6. **Shadow before ship.** AI and routing challengers run beside the champion on the same inputs and are compared offline before they serve anything.
7. **Reproducible.** Each run stores git SHA, versions, hardware, dataset hash and seed. Deterministic suites must give identical output on rerun (the lab's md5 rule).
8. **Privacy.** No private persons' phones or emails in any dataset; names only when the task needs them. While the repository is public (`docs/22` §6 #1), datasets with person-level rows stay out of git.

## 2. Result record

Each suite writes `research/findings/bench-<suite>-<date>.json`:

```json
{
  "suite": "B-XFM-1 permit_parties",
  "date": "2026-11-28",
  "git_sha": "…", "versions": {"duckdb": "2.0.0"}, "hardware": "4 vCPU / 15 GB",
  "dataset": {"path": "data/raw/permits/page-*.csv", "sha256": "…", "rows": 854069},
  "champion": "list_index_single_scan",
  "variants": {"…": {"quality": {"same_rows_as_champion": true}, "cost": {"median_seconds": 1.527}}},
  "verdict": "champion keeps | challenger wins | rejected (quality) | inconclusive"
}
```

## 3. Suites

Status: **exists** (harness committed and run), **partial**, **new** (specified here, not built).

| Suite | Measures | Dataset | Quality metric | Cost metric | Acceptance | Status |
| --- | --- | --- | --- | --- | --- | --- |
| **B-DEV** development agents | Can an agent finish representative repo tasks? | 10 tasks from real history (add a deal field, fix a scanner bug, add a migration, a docs update) each with hidden acceptance tests | pass rate, regressions introduced | wall time, correction cycles, tokens when the platform exposes them | a rules/skills change must not lower pass rate | new; agent telemetry is [U] |
| **B-COL** collection efficiency | Requests, bytes and seconds per new usable item | live sources plus recorded HTTP fixtures for replay | new in-region items found, freshness lag | requests, bytes, seconds, retries (`data/metrics/*`) | ≥ same new items at ≤ cost | partial: event-scan metrics exist; replay fixtures new |
| **B-XFM** data transformations | Warehouse steps on frozen raw pages | permits export of 2026-11-28 (854,069 rows) | exact row equality (EXCEPT ALL both ways) | median seconds of 3 fresh processes, peak RSS | equality required | **exists**: `python -m research.bench.permit_parties` |
| **B-ER** entity resolution | Same contractor, organization, venue or event across sources | labeled pairs: permit contractor ↔ Overture place ↔ business license; event duplicates across Park/DCASE/RSS/Eventbrite | precision, recall, F1 | seconds per 1k pairs | F1 ≥ champion − 1 pt and precision ≥ 0.95 for auto-merge | new; champion = `engine/enrich/names.py` token-set ratio |
| **B-CLS** classification | Trade flags on permits and violations | 400 stratified records, labeled | precision and recall per trade | seconds | no trade loses > 2 pts recall | new |
| **B-EVT** event detection | Is it an event; date, venue, city, size | ~300 scanner items stratified by source, 30% held out by date | field accuracy, date exact-match | tokens, $ and seconds per item | field accuracy ≥ champion − 1 pt | new; champion = `rule_extract` |
| **B-INT** purchasing intent | 8-level taxonomy of `docs/25` §3 | ~300 items (public posts, listings, permits), founder-labeled, agent pre-labels reviewed | macro-F1, confusion matrix, recall of levels 1–3 | tokens, $ per item | macro-F1 ≥ champion − 1 pt, no level-1–3 recall drop > 3 pts | new; champion = `INTENT_RE` + vendor hints |
| **B-MM** multimodal flyers | Text, date, venue, contact-free fields from flyer images and PDFs | 50 public flyers with transcriptions (permission recorded per item) | field accuracy | $ and seconds per image | as B-EVT | new |
| **B-SCORE** lead scoring | Ranking quality | existing backtests (BT1–BT9); event outcomes once deals exist | lift, top-k precision, calibration | — | out-of-time lift ≥ champion | partial: backtests exist |
| **B-VEND** vendor matching | Right vendors for a requirement | founder-judged requirement → candidate lists | precision@5, coverage | seconds | precision@5 ≥ champion | new; needs `docs/26` schema |
| **B-PRICE** pricing math | Line items, fees, tax, rounding | golden quotes (exact cents) plus property-based tests | exact equality; invariants (total = sum of lines; never above a hard budget when a feasible option exists) | — | 100% | new |
| **B-PKG** package generation | Feasible, in-budget, good packages | small instances solved exhaustively for ground truth | feasibility, budget compliance, optimality gap | ms per package set | gap ≤ 2% on small instances, 100% feasibility | new |
| **B-AI** assistant correctness | Facts, privacy, links | 50 questions with expected tool facts; injection probes | facts match tool output, no invented numbers or names (D-028), valid links | tokens, $, rounds, latency (migration 010) | correctness ≥ champion, cost tracked | partial: **B-AI-1** payload harness `npm run bench:assistant` exists |
| **B-REC** workflow recovery | Interrupt and resume | scripted kills during sync, scan, migrate | completed output identical to an uninterrupted run | extra seconds | identical | partial: migrate twice (idempotent) and late-trigger gate tests exist |
| **B-SEC** security | Auth, isolation, limits, injection, secrets | scripted checks | all pass | — | 100% | partial: **B-SEC-2** race harness (`web/scripts/bench-rate-limit-race.mjs`), simulated-viewer tests |
| **B-APP** application | Latency, payload, memory | production build on frozen `web/data` | — | first/warm ms, KB, RSS | no route slower than +20% | **exists**: `research/bench/route_latency.py`, `web/scripts/bench-snapshot-parse.mjs` |
| **B-BIZ** business outcomes | Funnel and profit per source; per-result economics (`docs/29`) | `/deals` export and result ledger, weekly | booked deals, verified results, revenue, profit, verification rate, unreported wins found, reversal rate | founder minutes, acquisition cost, days from introduction to cash | tracked KPI, not a gate | new; data [U] (`docs/22` §4.6) |
| **B-MODEL** model evaluation | Which model, at what price, for which task | B-EVT, B-INT, B-MM, B-ER, a B-AI subset, B-DEV | per-suite quality | $ per 1k items, p50/p95 latency, failure rate | registry entry updated (`docs/24` §5) | new |

## 4. Current champions and baselines

| Suite | Champion | Baseline [M] |
| --- | --- | --- |
| B-XFM-1 | `engine.warehouse.permit_parties_sql` (single pass) | 1.53 s vs 5.90 s for the old union; identical 2,959,988 rows |
| B-COL (event scan) | `event_scan --public-only --no-llm` | 11.95 s, 24 requests, 3.96 MB, 287 kept from 313 raw |
| B-APP-1 | `next start`, PGlite | first request 1,496 ms; warm 14–58 ms |
| B-APP-2 | `snapshot.json` | 61.7 ms parse, +40.3 MB heap |
| B-AI-1 | `askAssistant` | 12,184 / 16,792 chars per round; 13,034-char largest tool result |
| B-SEC-2 | atomic upsert | 60 of 120 admitted (old check: 119–120 of 120) |

## 5. Labeling and datasets

- **Where:** `research/bench/datasets/<suite>/<version>.jsonl` plus `MANIFEST.json` (source URL, collection date, permission basis, SHA-256, labeler, label date, split). Person-level rows wait for a private repository.
- **Who labels:** the founder labels intent (B-INT) and vendor matches (B-VEND); an agent pre-labels, the founder reviews disagreements. When two people label the same items, report Cohen's kappa.
- **Size first, then grow:** 300 items is enough to tell a 10-point difference apart; grow sets when champion and challenger land within 3 points.
- **Leakage:** examples used to write prompts or rules move to dev; the test split is never read while tuning.

## 6. How BricklineBench changes the workflow

Observe → Diagnose → Propose → **Benchmark** → Review → Implement → Monitor → Revert. A pull request that claims a speed, cost or quality gain cites a suite result; CI runs the deterministic suites that are fast (unit tests now; B-XFM on a small fixture next). Slower suites run on demand and before releases. Replacing a champion appends to `docs/decision-log.md` when it changes behavior users see.
