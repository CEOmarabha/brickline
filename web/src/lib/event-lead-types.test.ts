import assert from "node:assert/strict";
import { test } from "node:test";
import { type EventLead, leadTypeLabel } from "./event-lead-types";

const row: EventLead = {
  item_hash: "h",
  source: "eventbrite",
  source_url: "https://example.test/e",
  title: "Holiday market",
  start: null,
  venue: null,
  city: null,
  region: "chicagoland",
  host_org: null,
  score: 10,
  review_status: "new",
};

test("booth recruitment and service requests are labelled", () => {
  assert.match(leadTypeLabel({ ...row, lead_type: "booth_recruitment" }) ?? "", /Booth recruitment/);
  assert.equal(leadTypeLabel({ ...row, lead_type: "service_request" }), "Service request");
});

test("plain events, old rows and unknown types get no label", () => {
  assert.equal(leadTypeLabel({ ...row, lead_type: "event" }), null);
  assert.equal(leadTypeLabel(row), null);
  assert.equal(leadTypeLabel({ ...row, lead_type: "something_else" }), null);
});
