// BricklineBench B-APP-2 (docs/23): read + JSON.parse time and heap growth for every web/data/*.json file.
//   cd web && node --expose-gc scripts/bench-snapshot-parse.mjs
import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";

const dir = path.join(process.cwd(), "data");
const rows = [];
for (const name of readdirSync(dir).filter((f) => f.endsWith(".json")).sort()) {
  const file = path.join(dir, name);
  const times = [];
  let heapDeltaMb = 0;
  for (let i = 0; i < 7; i++) {
    globalThis.gc?.();
    const before = process.memoryUsage().heapUsed;
    const started = process.hrtime.bigint();
    const parsed = JSON.parse(readFileSync(file, "utf8"));
    times.push(Number(process.hrtime.bigint() - started) / 1e6);
    if (i === 0) heapDeltaMb = (process.memoryUsage().heapUsed - before) / 1e6;
    if (parsed === undefined) throw new Error(`empty ${name}`);
  }
  times.sort((a, b) => a - b);
  rows.push({
    file: name,
    mb: +(statSync(file).size / 1e6).toFixed(2),
    medianMs: +times[3].toFixed(1),
    heapDeltaMb: +heapDeltaMb.toFixed(1),
  });
}
console.log(JSON.stringify({ node: process.version, totalMb: +rows.reduce((t, r) => t + r.mb, 0).toFixed(2), rows }, null, 2));
