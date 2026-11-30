// BricklineBench B-SEC-2 (docs/23): concurrent assistant requests against the hourly limit, old vs new SQL.
// Needs a disposable local Postgres; everything happens in a throwaway schema that is dropped afterwards.
//   BENCH_DATABASE_URL=postgres://user@localhost:5432/scratch node scripts/bench-rate-limit-race.mjs
import pg from "pg";

const url = process.env.BENCH_DATABASE_URL?.trim() ?? "";
const host = url ? new URL(url).hostname : "";
if (!["localhost", "127.0.0.1", "::1"].includes(host)) {
  console.error("Set BENCH_DATABASE_URL to a disposable local database (localhost only).");
  process.exit(2);
}

const N = 120;
const LIMIT = 60;
const TRIALS = 5;
const schema = `bricklinebench_${process.pid}`;
const pool = new pg.Pool({ connectionString: url, max: 20, options: `-c search_path=${schema}` });

async function oldCheck(owner) {
  const recent = await pool.query(
    "select count(*)::int as n from assistant_usage where owner_id = $1 and created_at > now() - interval '1 hour'",
    [owner],
  );
  if ((recent.rows[0]?.n ?? 0) >= LIMIT) return false;
  await pool.query("insert into assistant_usage (owner_id) values ($1)", [owner]);
  return true;
}

async function newCheck(owner) {
  const r = await pool.query(
    `insert into assistant_rate_window (owner_id, window_start, requests)
     values ($1, date_trunc('hour', now()), 1)
     on conflict (owner_id, window_start) do update set requests = assistant_rate_window.requests + 1
     returning requests`,
    [owner],
  );
  return r.rows[0].requests <= LIMIT;
}

try {
  await pool.query(`create schema ${schema}`);
  await pool.query(`
    create table assistant_usage (id bigserial primary key, owner_id text not null, created_at timestamptz not null default now());
    create table assistant_rate_window (owner_id text not null, window_start timestamptz not null,
      requests integer not null default 0, primary key (owner_id, window_start));
  `);
  const result = { concurrent: N, limit: LIMIT, trials: TRIALS };
  for (const [label, check] of [["old_count_then_insert", oldCheck], ["new_atomic_upsert", newCheck]]) {
    const admitted = [];
    for (let trial = 0; trial < TRIALS; trial++) {
      const owner = `${label}-${trial}`;
      admitted.push((await Promise.all(Array.from({ length: N }, () => check(owner)))).filter(Boolean).length);
    }
    result[label] = admitted;
  }
  console.log(JSON.stringify(result, null, 2));
} finally {
  await pool.query(`drop schema if exists ${schema} cascade`);
  await pool.end();
}
