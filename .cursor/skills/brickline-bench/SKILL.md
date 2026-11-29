---
name: brickline-bench
description: Run Brickline's baseline measurements and BricklineBench harnesses (warehouse SQL, event scan metrics, web latency and snapshot parse, assistant payload, rate-limit race) and record results. Use when asked to measure, benchmark, profile or re-baseline Brickline, or before and after an optimization.
---

# BricklineBench runbook

Read `docs/23-bricklinebench.md` for the rules. Label every number [M] measured, [E] estimate or [U] unknown.

## Engine

```bash
python -m unittest discover -s tests -t .
pip install coverage   # not a project dependency
python -m coverage run --source=engine -m unittest discover -s tests -t . && python -m coverage report | tail -1
# B-COL: a real public scan; writes data/metrics/event-scan-<date>.json. Restore the tracked output afterwards.
python -m engine.leads.event_scan --public-only --no-llm
git checkout -- web/data/event-leads.json web/data/event-digest.json
# B-XFM-1: needs data/raw/permits (python -m engine.warehouse sync --only permits, ~6 min, 443 MB)
python -m research.bench.permit_parties --date $(date +%F)
```

## Web (`cd web`)

```bash
npm run bench:assistant > /tmp/assistant-payload.json           # B-AI-1, no network
node --expose-gc scripts/bench-snapshot-parse.mjs                 # B-APP-2
env -u DATABASE_URL npm run build
env -u DATABASE_URL -u CURSOR_APP_ID BRICKLINE_ALLOW_SIMULATED_VIEWER=1 npx next start -p 4318 &
python -m research.bench.route_latency --base http://127.0.0.1:4318   # B-APP-1, from the repo root, fresh server
BENCH_DATABASE_URL=postgres://user@localhost:5432/scratch node scripts/bench-rate-limit-race.mjs   # B-SEC-2, local only
```

## Record

- Write `research/findings/bench-<suite>-<date>.json` (suite, date, git SHA, versions, hardware, dataset hash, variants, verdict).
- Update the baseline tables in `docs/22` §4 and `docs/23` §4 only with measured values, with the date.
- Never commit raw data, page text, person-level rows or secrets.
