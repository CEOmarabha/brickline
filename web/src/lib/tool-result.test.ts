import assert from "node:assert/strict";
import { test } from "node:test";
import { fitToolResult } from "./tool-result";

test("small results pass through unchanged", () => {
  const result = { total: 2, leads: [{ id: "a" }, { id: "b" }] };
  assert.equal(fitToolResult(result, 1000), JSON.stringify(result));
});

test("long lists are shortened into valid JSON with omission metadata", () => {
  const leads = Array.from({ length: 200 }, (_, i) => ({ id: `lead-${i}`, address: `${i} W Example St`, note: "x".repeat(40) }));
  const text = fitToolResult({ total_matches: 200, leads }, 4000);
  assert.ok(text.length <= 4000);
  const parsed = JSON.parse(text);
  assert.equal(parsed.result.total_matches, 200);
  const shortened = parsed.truncated.lists_shortened;
  assert.equal(shortened.length, 1);
  assert.equal(shortened[0].path, "$.leads");
  assert.equal(shortened[0].total, 200);
  assert.equal(parsed.result.leads.length, shortened[0].kept);
  assert.ok(parsed.result.leads.length < 200);
  assert.deepEqual(parsed.result.leads[0], leads[0]);
});

test("the largest list is shortened first", () => {
  const small = Array.from({ length: 5 }, (_, i) => ({ n: i }));
  const big = Array.from({ length: 100 }, (_, i) => ({ n: i, pad: "y".repeat(30) }));
  const parsed = JSON.parse(fitToolResult({ small, nested: { big } }, 2500));
  assert.equal(parsed.result.small.length, 5);
  assert.equal(parsed.truncated.lists_shortened[0].path, "$.nested.big");
});

test("results that cannot fit become an explicit error", () => {
  const parsed = JSON.parse(fitToolResult({ text: "z".repeat(5000) }, 500));
  assert.equal(parsed.error, "Result too large to send");
  assert.equal(parsed.original_chars, JSON.stringify({ text: "z".repeat(5000) }).length);
});
