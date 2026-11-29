import assert from "node:assert/strict";
import { test } from "node:test";
import { simulatedViewerAllowed } from "./viewer-policy";

test("development servers keep the simulated viewer", () => {
  assert.equal(simulatedViewerAllowed("development", undefined), true);
});

test("production builds refuse it without the opt-in", () => {
  assert.equal(simulatedViewerAllowed("production", undefined), false);
  assert.equal(simulatedViewerAllowed("production", "0"), false);
  assert.equal(simulatedViewerAllowed("production", "true"), false);
});

test("production builds accept it only with BRICKLINE_ALLOW_SIMULATED_VIEWER=1", () => {
  assert.equal(simulatedViewerAllowed("production", "1"), true);
});
