import assert from "node:assert/strict";
import { test } from "node:test";
import { onPublishedHost, storageMode } from "./storage-mode";

test("a DATABASE_URL means saves go to the database", () => {
  assert.equal(storageMode("postgres://user@db.example/app"), "database");
});

test("no DATABASE_URL means temporary in-memory storage", () => {
  assert.equal(storageMode(undefined), "temporary");
  assert.equal(storageMode("   "), "temporary");
});

test("CURSOR_APP_ID marks a published host", () => {
  assert.equal(onPublishedHost("app_123"), true);
  assert.equal(onPublishedHost(undefined), false);
  assert.equal(onPublishedHost(""), false);
});
