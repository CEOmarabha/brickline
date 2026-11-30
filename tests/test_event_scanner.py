"""Unit tests for the daily event-lead scanner (no live social logins)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from engine.collect.event_feeds import (
    PARK_FRESHNESS_SOURCE,
    PARK_META_URL,
    check_park_district_freshness,
    park_freshness_note,
    park_row_wanted,
)
from engine.collect.http import FetchError
from engine.collect.social import facebook, session, throttle
from engine.collect.social import listings as listings_mod
from engine.collect.social.listings import parse_eventbrite_page
from engine.collect.social.providers import page_looks_blocked, tavily_enabled
from engine.leads import event_extract, event_store
from engine.leads.event_models import RawEvent, strip_personal_contacts
from engine.leads.event_scan import build_rows, check_digest_age, collect_all, reclassify_previous, run


class ParkSliceTests(unittest.TestCase):
    lo = date(2026, 11, 25)
    hi = date(2027, 3, 25)

    def test_tentative_festival_is_kept(self):
        row = {
            "permit_status": "Tentative",
            "reservation_start_date": "2026-12-12",
            "event_type": "Permit - Festival",
        }
        self.assertTrue(park_row_wanted(row, self.lo, self.hi))

    def test_waiting_decision_event_is_kept(self):
        row = {
            "permit_status": "Waiting Decision",
            "reservation_start_date": "2026-12-01",
            "event_type": "Permit - Event Athletic",
        }
        self.assertTrue(park_row_wanted(row, self.lo, self.hi))

    def test_wedding_without_held_status_is_kept(self):
        row = {
            "permit_status": "Tentative",
            "reservation_start_date": "2027-02-14",
            "event_type": "Venue Rental - Wedding",
        }
        self.assertTrue(park_row_wanted(row, self.lo, self.hi))

    def test_denied_is_dropped(self):
        row = {
            "permit_status": "Stage Denied",
            "reservation_start_date": "2026-12-12",
            "event_type": "Venue Rental - Wedding",
        }
        self.assertFalse(park_row_wanted(row, self.lo, self.hi))

    def test_past_is_dropped(self):
        row = {
            "permit_status": "Approved",
            "reservation_start_date": "2026-11-01",
            "event_type": "Permit - Festival",
        }
        self.assertFalse(park_row_wanted(row, self.lo, self.hi))


class ExtractTests(unittest.TestCase):
    def test_geo_fence(self):
        self.assertEqual(event_extract.geo_region("wedding in Hammond IN"), "nw_indiana")
        self.assertEqual(event_extract.geo_region("festival downtown Milwaukee"), "milwaukee")
        chicago = RawEvent(
            source="facebook",
            source_url="https://www.facebook.com/events/1",
            title="Looking for a DJ in Chicago",
            text="Need a DJ for a quinceanera in Chicago",
        )
        self.assertTrue(event_extract.in_fence(chicago))
        elsewhere = RawEvent(
            source="facebook",
            source_url="https://www.facebook.com/events/2",
            title="Austin TX wedding",
            text="looking for a DJ in Austin Texas",
        )
        self.assertFalse(event_extract.in_fence(elsewhere))

    def test_vendor_needs_and_score(self):
        item = RawEvent(
            source="chicago_park_district",
            source_url="https://data.cityofchicago.org/d/pk66-w54g",
            title="Need a caterer and a DJ",
            start="2026-12-20",
            venue="Grant Park",
            city="Chicago",
            region="chicagoland",
            text="Need a caterer and a DJ for 200 guests",
            host_org="Friends of Grant Park",
        )
        extracted = event_extract.enrich(item, use_llm=False)
        self.assertIn("dj", extracted["vendor_needs"])
        self.assertIn("caterer", extracted["vendor_needs"])
        self.assertEqual(extracted["est_size"], 200)
        row = {**item.to_dict(), **extracted, "start": extracted["date"]}
        row["score"] = event_extract.score(row, date(2026, 11, 25))
        self.assertGreater(row["score"], 40)

    def test_dedup_same_name_date_venue(self):
        a = {
            "item_hash": "a",
            "event_name": "Summer Fest",
            "start": "2026-07-04",
            "venue": "Grant Park",
            "score": 10,
        }
        b = {
            "item_hash": "b",
            "event_name": "Summer Fest",
            "start": "2026-07-04",
            "venue": "Grant Park",
            "score": 40,
        }
        kept = event_extract.dedup([a, b])
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["item_hash"], "b")

    def test_phones_stripped_from_text(self):
        text = strip_personal_contacts("Call Jane at (312) 555-0199 or jane@gmail.com")
        self.assertNotIn("555", text)
        self.assertNotIn("jane@gmail.com", text)
        self.assertIn("[phone withheld]", text)
        self.assertIn("[email withheld]", text)

    def test_item_hash_stable(self):
        a = RawEvent(source="rss", source_url="https://ex.test/e", title="Fest", start="2026-12-01")
        b = RawEvent(source="rss", source_url="https://ex.test/e", title="Fest", start="2026-12-01")
        self.assertEqual(a.item_hash(), b.item_hash())

    def test_llm_available_openai_compatible(self):
        with patch.dict(
            os.environ,
            {"ANTHROPIC_API_KEY": "", "GEMINI_API_KEY": "", "OPENAI_API_KEY": "", "OPENAI_BASE_URL": ""},
            clear=False,
        ):
            os.environ.pop("ANTHROPIC_API_KEY", None)
            os.environ.pop("GEMINI_API_KEY", None)
            os.environ.pop("OPENAI_API_KEY", None)
            os.environ.pop("OPENAI_BASE_URL", None)
            self.assertFalse(event_extract.llm_available())
        with patch.dict(
            os.environ,
            {
                "GEMINI_API_KEY": "abc",
                "ANTHROPIC_API_KEY": "",
                "OPENAI_BASE_URL": "",
                "OPENAI_API_KEY": "",
            },
            clear=False,
        ):
            os.environ.pop("ANTHROPIC_API_KEY", None)
            os.environ.pop("OPENAI_BASE_URL", None)
            os.environ.pop("OPENAI_API_KEY", None)
            self.assertTrue(event_extract.llm_available())
            base, key, model = event_extract.openai_endpoint()
            self.assertIn("generativelanguage.googleapis.com", base)
            self.assertEqual(key, "abc")
            self.assertTrue(model)
        with patch.dict(
            os.environ,
            {
                "OPENAI_BASE_URL": "http://localhost:11434/v1",
                "OPENAI_API_KEY": "",
                "GEMINI_API_KEY": "",
                "ANTHROPIC_API_KEY": "",
            },
            clear=False,
        ):
            os.environ.pop("ANTHROPIC_API_KEY", None)
            os.environ.pop("GEMINI_API_KEY", None)
            os.environ.pop("OPENAI_API_KEY", None)
            base, key, model = event_extract.openai_endpoint()
            self.assertEqual(base, "http://localhost:11434/v1")
            self.assertEqual(key, "ollama")
            self.assertEqual(model, "llama3.2")

    def test_openai_extract_drops_invented_contacts(self):
        payload = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "event_name": "Grant Park Fest",
                                "phone": "312-555-0199",
                                "email": "host@gmail.com",
                                "vendor_needs": ["dj"],
                                "confidence": 0.9,
                                "evidence_quote": "Need a DJ",
                            }
                        )
                    }
                }
            ]
        }

        class _Resp:
            def read(self):
                return json.dumps(payload).encode()

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        item = RawEvent(
            source="eventbrite",
            source_url="https://www.eventbrite.com/e/grant-park-fest-tickets-1",
            title="Grant Park Fest",
            text="Need a DJ in Chicago",
            city="Chicago",
        )
        with patch.dict(
            os.environ,
            {
                "GEMINI_API_KEY": "test-key",
                "ANTHROPIC_API_KEY": "",
                "OPENAI_BASE_URL": "",
                "OPENAI_API_KEY": "",
            },
            clear=False,
        ):
            os.environ.pop("ANTHROPIC_API_KEY", None)
            os.environ.pop("OPENAI_BASE_URL", None)
            os.environ.pop("OPENAI_API_KEY", None)
            with patch("urllib.request.urlopen", return_value=_Resp()):
                out = event_extract.llm_extract(item)
        self.assertIsNotNone(out)
        self.assertEqual(out["event_name"], "Grant Park Fest")
        self.assertNotIn("phone", out)
        self.assertNotIn("email", out)
        self.assertEqual(out["vendor_needs"], ["dj"])


class PurchasingIntentTests(unittest.TestCase):
    def park(self, title: str, event_type: str) -> RawEvent:
        return RawEvent(
            source="chicago_park_district",
            source_url="https://data.cityofchicago.org/d/pk66-w54g",
            title=title,
            start="2026-12-09",
            venue="Example Park Fieldhouse",
            city="Chicago",
            region="chicagoland",
            text=f"{event_type} · {title} · Example Park Fieldhouse",
        )

    def test_tree_lighting_is_not_a_lighting_need(self):
        for title in ("Christmas Tree Lighting (Non-exclusive Use)", "Holiday Tree Lighting Celebration"):
            got = event_extract.enrich(self.park(title, "Permit - Event 1 Cluster 1"), use_llm=False)
            self.assertEqual(got["vendor_needs"], [], title)
            self.assertFalse(got["intent"], title)
            self.assertEqual(got["lead_type"], "event", title)
        self.assertEqual(event_extract.vendor_needs_of("We rent uplighting and string lights"), ["lighting"])

    def test_venue_rental_permit_is_not_a_venue_need(self):
        got = event_extract.enrich(self.park("Holiday Party", "Venue Rental - Social"), use_llm=False)
        self.assertNotIn("venue", got["vendor_needs"])
        self.assertFalse(got["intent"])
        self.assertEqual(got["lead_type"], "event")

    def test_marketing_copy_is_not_a_request(self):
        for text in (
            "Looking for something to do this weekend? Join us downtown.",
            "Need a light bite and a drink before the show?",
            "Live DJ tonight, tickets on sale now",
        ):
            self.assertEqual(event_extract.classify(text)["lead_type"], "event", text)

    def test_service_requests(self):
        for text in (
            "Need a DJ and a tent for a quinceanera June 14 in Cicero, 150 guests",
            "Who do you recommend for wedding photography in Naperville?",
            "Photo booth rental for our gala, need quotes",
            "Busco DJ para fiesta en Pilsen",
        ):
            got = event_extract.classify(text)
            self.assertEqual(got["lead_type"], "service_request", text)
            self.assertTrue(got["intent"], text)
            self.assertFalse(got["vendor_call"], text)
            self.assertTrue(got["evidence_quote"], text)

    def test_vendor_calls_are_booth_recruitment(self):
        for text in (
            "VENDORS WANTED!!! Winter vendor fair on Saturday, December 12th",
            "Calling all vendors for this year's Christmas bazaar, December 6th",
            "Holiday Vendor Market 2026 - Shop Local & Apply for a Booth",
            "Booths $125-$150. Complete your vendor application on the checkout page.",
            "We are now accepting vendors! This is our largest vendor market.",
            "2026 Holiday Gift Fair - Call for Vendors",
            "Outdoor spaces $20 for vendors, food trucks welcome",
            "If you are a vendor interested in participating, contact the events office.",
            "Interested in being a vendor? Submit the form below.",
        ):
            got = event_extract.classify(text)
            self.assertEqual(got["lead_type"], "booth_recruitment", text)
            self.assertTrue(got["vendor_call"], text)
            self.assertFalse(got["intent"], text)

    # Titles from the Nov 29 lead audit, each with a paraphrase of the recruiting line on its public page.
    NOV_29_MARKETS = (
        ("GCSC Holiday Help Fair", "Vendor Registration and Volunteer Registration are open."),
        ("NIEC Holiday Craft Market", "Vendor Opportunities: we welcome a wide variety of makers."),
        ("Markets for Makers DuPage Holiday Market", "Submit your vendor application for December 12-13."),
        (
            "Geneva Winter Wonderland Market",
            "Booths $125-$150. Complete your vendor application at checkout.",
        ),
        ("Sullivan HS Holiday Bazaar", "Vendor tables are $40. Calling all vendors!"),
        ("Christmas N' Da Hood Toy Giveaway", "Virtual vendors wanted: businesses can participate."),
        ("Winter Vendor Fair", "VENDORS WANTED!!! Free for vendors."),
        ("Deer District Holiday Market", "Deer District is inviting local vendors to take part."),
        ("Holiday Shop & Sip", "Outdoor vendors wanted, spaces $20."),
        ("Merry & Bright Holiday Market", "WE ARE NOW ACCEPTING VENDORS!"),
        ("Guides Holiday Sip N Shop", "11 vendors wanted."),
        ("Circle City Holiday Makers & Shopping Festival", "Vendor Opportunities: applications are welcome."),
        ("Winter Fest 2026", "Calling All Vendors! Vendor Registration is now open."),
        ("Holiday Faire at the Square", "Vendor Application - artisans, makers, vintage and food."),
        ("Hometown Santa Market", "Market guidelines and vendor application timeline."),
        ("Chicago Holiday Vendor Market", "Shop Local & Apply for a Booth"),
        (
            "Chicago Ultimate Small Business & Marketplace",
            "Vendor spaces are limited, reserve your booth early.",
        ),
        (
            "Christmas at the Civic Pop-up Market",
            "If you are a vendor interested in participating, contact us.",
        ),
        ("Holiday Market & Cookie Sale", "VENDOR APPLICATION"),
        ("Inclusive Bean Holiday Market", "Vendor Application"),
        ("St. Benedict Christmas Bazaar", "Calling all vendors for this year's Christmas Bazaar."),
        ("DANK Haus Weihnachtsmarkt", "Interested in being a vendor? Submit the vendor application."),
        ("OLMC Christmas Market", "Be A Vendor: join us as a vendor at our Christmas Market."),
        ("Milwaukee Winter Wonderland Craft & Vendor Market", "Vendor waitlist only."),
        ("FBBG Holiday Gift Fair", "Call for Vendors"),
    )

    def test_nov_29_markets_are_booth_recruitment(self):
        for title, line in self.NOV_29_MARKETS:
            got = event_extract.classify(f"{title} {line}")
            self.assertEqual(got["lead_type"], "booth_recruitment", title)
            self.assertFalse(got["intent"], title)

    def test_nov_29_market_titles_alone_are_events(self):
        # A market name says nothing about whether booths are still open; the page has to say so.
        for title, _ in self.NOV_29_MARKETS:
            self.assertEqual(event_extract.classify(title)["lead_type"], "event", title)
        full = "Valparaiso YMCA Holiday Market. We're thrilled to welcome a full lineup of amazing vendors."
        self.assertEqual(event_extract.classify(full)["lead_type"], "event")

    def test_vendor_call_wins_over_service_words(self):
        got = event_extract.classify("Vendors wanted: crafters and caterers, need a few more food trucks")
        self.assertEqual(got["lead_type"], "booth_recruitment")
        self.assertFalse(got["intent"])

    def test_full_vendor_lineup_is_not_recruiting(self):
        text = "We're thrilled to welcome a full lineup of amazing vendors offering handcrafted gifts"
        self.assertEqual(event_extract.classify(text)["lead_type"], "event")
        self.assertEqual(event_extract.classify("Photo booth available all night")["lead_type"], "event")

    def test_rule_extract_sets_lead_fields(self):
        item = RawEvent(
            source="eventbrite",
            source_url="https://www.eventbrite.com/e/example",
            title="Holiday Market - Vendors Wanted",
            text="Holiday market in Wheaton IL. Vendor spaces are limited.",
        )
        got = event_extract.enrich(item, use_llm=False)
        self.assertEqual(got["lead_type"], "booth_recruitment")
        self.assertTrue(got["vendor_call"])
        self.assertIn("Vendors Wanted", got["evidence_quote"])

    def test_reclassify_stored_rows(self):
        stale = {
            "item_hash": "x",
            "source": "chicago_park_district",
            "title": "Christmas Tree Lighting (Non-exclusive Use)",
            "text": "Permit - Event 1 Cluster 1 · Christmas Tree Lighting (Non-exclusive Use)",
            "vendor_needs": ["lighting"],
            "intent": True,
            "extractor": "rules",
            "first_seen": "2026-11-25T08:00:00-06:00",
            "start": "2026-12-09",
            "score": 64.0,
        }
        got = reclassify_previous({"x": stale}, date(2026, 11, 29))["x"]
        self.assertEqual(got["vendor_needs"], [])
        self.assertFalse(got["intent"])
        self.assertEqual(got["lead_type"], "event")
        self.assertLess(got["score"], stale["score"])
        model = {**stale, "extractor": "llm", "vendor_needs": ["dj"], "evidence_quote": "model quote"}
        kept = event_extract.reclassify(model)
        self.assertEqual(kept["vendor_needs"], ["dj"])
        self.assertEqual(kept["evidence_quote"], "model quote")

    def test_counts_by_lead_type(self):
        counts = event_store._counts(
            [{"lead_type": "booth_recruitment"}, {"lead_type": "event"}, {"lead_type": "event"}, {}]
        )
        self.assertEqual(counts["byLeadType"], {"booth_recruitment": 1, "event": 2, "unclassified": 1})


class StoreTests(unittest.TestCase):
    def test_merge_keeps_review_status(self):
        previous = {
            "abc": {
                "item_hash": "abc",
                "content_hash": "old",
                "title": "Fest",
                "review_status": "contacted",
                "first_seen": "2026-11-01T00:00:00",
                "score": 1,
            }
        }
        incoming = [{"item_hash": "abc", "content_hash": "new", "title": "Fest renamed", "score": 9}]
        now = datetime(2026, 11, 25, 7, 0, tzinfo=ZoneInfo("America/Chicago"))
        merged = event_store.merge(previous, incoming, now)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["review_status"], "contacted")
        self.assertEqual(merged[0]["changed_at"][:10], "2026-11-25")
        self.assertFalse(merged[0]["is_new"])

    def test_local_reviews_without_postgres(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "event-lead-reviews.json"
            with patch.dict(
                os.environ, {"DATABASE_URL": "", "EVENT_LEAD_REVIEWS_PATH": str(path)}, clear=False
            ):
                os.environ.pop("DATABASE_URL", None)
                event_store.write_local_review("abc123deadbeef", "contacted")
                items = [{"item_hash": "abc123deadbeef", "review_status": "new", "title": "Fest"}]
                overlaid = event_store.apply_local_reviews(items)
                data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(overlaid[0]["review_status"], "contacted")
        self.assertEqual(data["reviews"]["abc123deadbeef"], "contacted")

    def test_local_reviews_skipped_when_postgres_url_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "event-lead-reviews.json"
            path.write_text(
                json.dumps({"reviews": {"abc123deadbeef": "rejected"}}),
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {"DATABASE_URL": "postgres://example/db", "EVENT_LEAD_REVIEWS_PATH": str(path)},
            ):
                items = [{"item_hash": "abc123deadbeef", "review_status": "new"}]
                overlaid = event_store.apply_local_reviews(items)
        self.assertEqual(overlaid[0]["review_status"], "new")

    def test_sanitize_drops_cookies(self):
        row = {
            "title": "Fest",
            "extra": {"cookie": "secret", "page": "https://www.facebook.com/events/"},
            "cookies": "c_user=1",
        }
        out = event_store.sanitize_for_ship(row)
        self.assertNotIn("cookies", out)
        self.assertNotIn("cookie", out["extra"])
        self.assertEqual(out["extra"]["page"], "https://www.facebook.com/events/")


CHI = ZoneInfo("America/Chicago")
HYGIENE_NOW = datetime(2026, 11, 30, 7, 5, tzinfo=CHI)


def _lead(item_hash: str, *, start=None, end=None, last_seen="2026-11-30T07:00:00-06:00", **extra) -> dict:
    row = {
        "item_hash": item_hash,
        "source": "tourism_rss",
        "title": item_hash,
        "start": start,
        "end": end,
        "last_seen": last_seen,
        "score": 1,
        "review_status": "new",
        "is_new": True,
    }
    row.update(extra)
    return row


class HygieneTests(unittest.TestCase):
    def test_drop_reasons_with_fixed_dates(self):
        cases = {
            "yesterday": (_lead("a", start="2026-11-29"), "past"),
            "today": (_lead("b", start="2026-11-30"), None),
            "running_through_dec_6": (_lead("c", start="2026-11-21", end="2026-12-06"), None),
            "ended_yesterday": (_lead("d", start="2026-11-27", end="2026-11-29"), "past"),
            "end_before_start_uses_start": (_lead("e", start="2026-12-05", end="2026-11-01"), None),
            "undated_recent": (_lead("f"), None),
            "seen_7_days_ago": (_lead("g", start="2026-12-12", last_seen="2026-11-23T07:05:00-06:00"), None),
            "unseen_8_days": (
                _lead("h", start="2026-12-12", last_seen="2026-11-22T07:00:00-06:00"),
                "unseen",
            ),
            "undated_unseen": (_lead("i", last_seen="2026-11-01T07:00:00-05:00"), "unseen"),
            "naive_last_seen": (_lead("j", last_seen="2026-11-29T07:00:00"), None),
        }
        for name, (row, reason) in cases.items():
            with self.subTest(name):
                self.assertEqual(event_store.drop_reason(row, HYGIENE_NOW), reason)

    def test_feed_dated_rss_item_still_running_is_not_past(self):
        # Visit Milwaukee RSS stores the feed's date as start; the text states the real run.
        text = (
            "11/20/2026 to 12/06/2026 - Friday, Nov 20: 4:00pm - 9:00pm Saturday, Nov 21 : 12:00pm - 10:00pm"
        )
        nov_25 = _lead("deer-25", start="2026-11-25", text=text, source="visit_milwaukee")
        nov_29 = _lead("deer-29", start="2026-11-29", text=text, source="visit_milwaukee")
        for row in (nov_25, nov_29):
            with self.subTest(row["item_hash"]):
                self.assertEqual(event_store.last_day(row), date(2026, 12, 6))
                self.assertIsNone(event_store.drop_reason(row, HYGIENE_NOW))
                self.assertIsNone(event_store.drop_reason(row, datetime(2026, 12, 6, 20, 0, tzinfo=CHI)))
                self.assertEqual(
                    event_store.drop_reason(row, datetime(2026, 12, 7, 7, 0, tzinfo=CHI)), "past"
                )

    def test_feed_date_alone_never_makes_an_item_past(self):
        cases = {
            "no_date_in_text": _lead(
                "winterland", start="2026-11-25", source="choose_chicago", text="Winterland at Gallagher Way"
            ),
            "open_ended": _lead(
                "weekly",
                start="2026-11-25",
                source="south_shore_cva",
                text="Starting 09/23/2026 - Wednesdays",
            ),
        }
        for name, row in cases.items():
            with self.subTest(name):
                self.assertIsNone(event_store.last_day(row))
                self.assertIsNone(event_store.drop_reason(row, HYGIENE_NOW))
        one_day = _lead(
            "plod", start="2026-11-26", source="south_shore_cva", text="11/26/2026 to 11/26/2026 - Run"
        )
        self.assertEqual(event_store.drop_reason(one_day, HYGIENE_NOW), "past")
        unseen = dict(cases["no_date_in_text"], last_seen="2026-11-20T07:00:00-06:00")
        self.assertEqual(event_store.drop_reason(unseen, HYGIENE_NOW), "unseen")
        permit = _lead(
            "permit", start="2026-11-25", source="chicago_park_district", text="Starting 09/23/2026"
        )
        self.assertEqual(event_store.drop_reason(permit, HYGIENE_NOW), "past")

    def test_stated_range_is_ignored_when_it_ended_before_the_stored_date(self):
        row = _lead("x", start="2026-11-25", text="Last year: 11/01/2025 to 11/30/2025")
        self.assertEqual(event_store.last_day(row), date(2026, 11, 25))
        self.assertEqual(event_store.drop_reason(row, HYGIENE_NOW), "past")
        self.assertIsNone(event_store.stated_range("13/40/2026 to 12/06/2026"))
        self.assertIsNone(event_store.stated_range("12/06/2026 to 11/20/2026"))

    def test_scan_window_keeps_feed_dated_item_that_is_still_running(self):
        item = RawEvent(
            source="visit_milwaukee",
            source_url="https://www.visitmilwaukee.org/event/deer-district-holiday-market/22768/",
            title="Deer District Holiday Market",
            start="2026-11-25",
            city="Milwaukee",
            region="milwaukee_se_wi",
            text="11/20/2026 to 12/06/2026 - Friday, Nov 20: 4:00pm - 9:00pm",
        )
        stale = RawEvent(
            source="visit_milwaukee",
            source_url="https://www.visitmilwaukee.org/event/old/1/",
            title="Old Fair",
            start="2026-11-25",
            city="Milwaukee",
            region="milwaukee_se_wi",
            text="11/20/2026 to 11/26/2026",
        )
        stats: dict[str, int] = {}
        with patch("engine.leads.event_scan.chicago_today", return_value=date(2026, 11, 30)):
            with patch("engine.leads.event_extract.in_fence", return_value=True):
                rows = build_rows([item, stale], use_llm=False, stats=stats)
        self.assertEqual([r["title"] for r in rows], ["Deer District Holiday Market"])
        self.assertEqual(stats["outside_window"], 1)

    def test_shipped_list_and_digest_hold_back_past_and_unseen_but_state_keeps_them(self):
        items = [
            _lead("upcoming", start="2026-12-12"),
            _lead("past", start="2026-11-20"),
            _lead("unseen", start="2026-12-20", last_seen="2026-11-10T07:00:00-06:00"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            leads = Path(tmp) / "event-leads.json"
            digest = Path(tmp) / "event-digest.json"
            state = Path(tmp) / "state.json"
            event_store.write_json(
                items, notes=[], as_of="2026-11-30", path=leads, now=HYGIENE_NOW, state_path=state
            )
            event_store.write_digest(items, as_of="2026-11-30", path=digest, now=HYGIENE_NOW)
            shipped = json.loads(leads.read_text(encoding="utf-8"))
            top = json.loads(digest.read_text(encoding="utf-8"))
            history = json.loads(state.read_text(encoding="utf-8"))
        self.assertEqual([r["item_hash"] for r in shipped["items"]], ["upcoming"])
        self.assertEqual(shipped["counts"]["total"], 1)
        self.assertEqual(shipped["counts"]["history"], 3)
        self.assertEqual(shipped["counts"]["dropped"], {"past": 1, "unseen": 1})
        self.assertEqual([r["item_hash"] for r in top["top"]], ["upcoming"])
        self.assertEqual(top["generatedAt"], HYGIENE_NOW.isoformat())
        self.assertEqual({r["item_hash"] for r in history["items"]}, {"upcoming", "past", "unseen"})

    def test_load_previous_keeps_history_and_prefers_the_later_last_seen(self):
        with tempfile.TemporaryDirectory() as tmp:
            leads = Path(tmp) / "event-leads.json"
            state = Path(tmp) / "state.json"
            state.write_text(
                json.dumps(
                    {
                        "items": [
                            _lead("old", start="2026-11-01", review_status="contacted"),
                            _lead("both", title="local copy", last_seen="2026-11-28T07:00:00-06:00"),
                        ]
                    }
                ),
                encoding="utf-8",
            )
            leads.write_text(
                json.dumps(
                    {"items": [_lead("both", title="ci copy", last_seen="2026-11-30T07:00:00-06:00")]}
                ),
                encoding="utf-8",
            )
            previous = event_store.load_previous(leads, state_path=state)
            only_shipped = event_store.load_previous(leads, state_path=Path(tmp) / "missing.json")
        self.assertEqual(set(previous), {"old", "both"})
        self.assertEqual(previous["both"]["title"], "ci copy")
        self.assertEqual(previous["old"]["review_status"], "contacted")
        self.assertEqual(set(only_shipped), {"both"})

    def test_digest_age_from_generated_at(self):
        with tempfile.TemporaryDirectory() as tmp:
            digest = Path(tmp) / "event-digest.json"
            digest.write_text(
                json.dumps({"asOf": "2026-11-29", "generatedAt": "2026-11-29T07:00:00-06:00"}),
                encoding="utf-8",
            )
            fresh = event_store.digest_age_hours(
                datetime(2026, 11, 30, 13, 0, tzinfo=CHI), digest, Path(tmp) / "x"
            )
            stale = event_store.digest_age_hours(
                datetime(2026, 11, 30, 13, 1, tzinfo=CHI), digest, Path(tmp) / "x"
            )
        self.assertAlmostEqual(fresh, 30.0)
        self.assertGreater(stale, 30.0)

    def test_digest_age_falls_back_to_leads_then_midnight(self):
        with tempfile.TemporaryDirectory() as tmp:
            digest = Path(tmp) / "event-digest.json"
            leads = Path(tmp) / "event-leads.json"
            digest.write_text(json.dumps({"asOf": "2026-11-25"}), encoding="utf-8")
            leads.write_text(
                json.dumps({"asOf": "2026-11-25", "generatedAt": "2026-11-25T16:43:49-06:00"}),
                encoding="utf-8",
            )
            from_leads = event_store.digest_generated_at(digest, leads)
            leads.write_text(
                json.dumps({"asOf": "2026-11-24", "generatedAt": "2026-11-24T08:00:00-06:00"}),
                encoding="utf-8",
            )
            from_midnight = event_store.digest_generated_at(digest, leads)
            missing = event_store.digest_generated_at(Path(tmp) / "none.json", leads)
        self.assertEqual(from_leads, datetime(2026, 11, 25, 16, 43, 49, tzinfo=CHI))
        self.assertEqual(from_midnight, datetime(2026, 11, 25, 0, 0, tzinfo=CHI))
        self.assertIsNone(missing)

    def test_check_digest_age_exit_codes(self):
        now = datetime(2026, 11, 30, 7, 5, tzinfo=CHI)
        with patch("engine.leads.event_scan.chicago_now", return_value=now):
            with patch(
                "engine.leads.event_store.digest_generated_at", return_value=now - timedelta(hours=29)
            ):
                self.assertEqual(check_digest_age(), 0)
            with patch(
                "engine.leads.event_store.digest_generated_at", return_value=now - timedelta(hours=31)
            ):
                self.assertEqual(check_digest_age(), 1)
            with patch("engine.leads.event_store.digest_generated_at", return_value=None):
                self.assertEqual(check_digest_age(), 1)

    def test_workflow_runs_the_freshness_check(self):
        workflow = Path(".github/workflows/event-scan.yml").read_text(encoding="utf-8")
        self.assertIn("python -m engine.leads.event_scan --check-digest-age", workflow)


class SessionTests(unittest.TestCase):
    def test_looks_logged_out(self):
        self.assertTrue(session.looks_logged_out("<html>Log in to continue</html>"))
        self.assertFalse(session.looks_logged_out("<html>c_user=123 logout</html>"))

    def test_cookie_header_from_json_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "facebook.cookies.json"
            path.write_text(
                json.dumps([{"name": "c_user", "value": "99", "domain": ".facebook.com"}]),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"EVENT_SCAN_SECRETS_DIR": tmp, "FB_COOKIE": ""}, clear=False):
                os.environ.pop("FB_COOKIE", None)
                os.environ.pop("FB_STORAGE_STATE", None)
                os.environ.pop("FB_COOKIES_FILE", None)
                header = session.load_cookie_header("facebook")
            self.assertIn("c_user=99", header or "")

    def test_playwright_storage_from_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"FB_COOKIE": "c_user=1; xs=abc", "EVENT_SCAN_SECRETS_DIR": tmp}):
                os.environ.pop("FB_STORAGE_STATE", None)
                path = session.playwright_storage_path("facebook")
                self.assertIsNotNone(path)
                data = json.loads(path.read_text(encoding="utf-8"))
                names = {c["name"] for c in data["cookies"]}
                self.assertIn("c_user", names)

    def test_facebook_extract_events_and_groups(self):
        html = """
        <html><title>Chicago events</title>
        <a href="https://www.facebook.com/events/12345">event</a>
        <a href="https://www.facebook.com/groups/nwiwedding/posts/99">group</a>
        <p>Looking for a DJ in Chicago for a wedding next month with 150 guests.</p>
        </html>
        """
        rows = facebook._extract("https://www.facebook.com/search/events?q=wedding", html)
        urls = {r["url"] for r in rows}
        self.assertTrue(any("events/12345" in u for u in urls))
        self.assertTrue(any("/groups/" in u for u in urls))

    def test_session_expired_is_graceful(self):
        with patch(
            "engine.collect.social.facebook._via_playwright", side_effect=session.SessionExpired("login wall")
        ):
            with patch("engine.collect.social.facebook._via_apify", return_value=[]):
                items, notes = facebook.collect_facebook(authenticated=True)
        self.assertEqual(items, [])
        self.assertTrue(any(n.get("status") == "session_expired" for n in notes))


class ThrottleTests(unittest.TestCase):
    def test_per_run_cap_and_jitter(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "social_throttle.json"
            slept = []
            with patch.object(throttle, "STATE", state):
                t = throttle.Throttle("facebook", min_delay=2, max_delay=3, max_per_run=2, max_per_hour=10)
                self.assertTrue(t.allow())
                t.wait(sleep=slept.append)
                self.assertTrue(t.allow())
                t.wait(sleep=slept.append)
                self.assertFalse(t.allow())
                self.assertEqual(t.remaining(), 0)
                self.assertGreaterEqual(slept[0], 2)
                self.assertLessEqual(slept[0], 3)

    def test_env_overrides(self):
        with patch.dict(os.environ, {"FB_MAX_PER_RUN": "4", "FB_MIN_DELAY": "1.5"}):
            t = throttle.Throttle("facebook", min_delay=10, max_delay=20, max_per_run=30)
            self.assertEqual(t.max_per_run, 4)
            self.assertEqual(t.min_delay, 1.5)


class ListingsTests(unittest.TestCase):
    def test_parse_eventbrite_city_page(self):
        body = """
        Upcoming in Chicago
        <a href="https://www.eventbrite.com/e/chicago-wedding-expo-tickets-12345">expo</a>
        Markdown: [Fest](https://www.eventbrite.com/e/grant-park-summer-fest-tickets-999)
        duplicate https://www.eventbrite.com/e/chicago-wedding-expo-tickets-12345
        """
        rows = parse_eventbrite_page(
            body,
            source_url="https://www.eventbrite.com/d/il--chicago/events/",
            region="chicagoland",
            city="Chicago",
        )
        urls = {r.source_url for r in rows}
        self.assertIn("https://www.eventbrite.com/e/chicago-wedding-expo-tickets-12345", urls)
        self.assertIn("https://www.eventbrite.com/e/grant-park-summer-fest-tickets-999", urls)
        self.assertEqual(len(rows), 2)
        titles = {r.title for r in rows}
        self.assertTrue(any("Wedding Expo" in (t or "") for t in titles))

    def test_eventbrite_search_api_not_referenced(self):
        source = Path(listings_mod.__file__).read_text(encoding="utf-8")
        self.assertNotIn("eventbriteapi.com/v3/events/search", source)

    def test_challenge_page_is_blocked(self):
        self.assertTrue(page_looks_blocked("Let's confirm you are human\nComplete the security check"))
        self.assertFalse(page_looks_blocked('<a href="https://www.eventbrite.com/e/fest-tickets-1">Fest</a>'))

    def test_tavily_enabled(self):
        with patch.dict(os.environ, {"TAVILY_API_KEY": "tvly-test"}, clear=False):
            self.assertTrue(tavily_enabled())
        with patch.dict(os.environ, {"TAVILY_API_KEY": ""}, clear=False):
            os.environ.pop("TAVILY_API_KEY", None)
            self.assertFalse(tavily_enabled())


class ScanGateTests(unittest.TestCase):
    def test_daily_gate_skips_before_seven(self):
        fake = datetime(2026, 11, 25, 6, 0, tzinfo=ZoneInfo("America/Chicago"))
        with patch("engine.leads.event_scan.chicago_now", return_value=fake):
            with patch("engine.leads.event_scan.collect_all") as collect:
                code = run(public_only=True, use_llm=False, require_chicago_hour=True)
        self.assertEqual(code, 0)
        collect.assert_not_called()

    def test_daily_gate_skips_when_todays_digest_exists(self):
        fake = datetime(2026, 11, 25, 15, 0, tzinfo=ZoneInfo("America/Chicago"))
        with patch("engine.leads.event_scan.chicago_now", return_value=fake):
            with patch("engine.leads.event_store.digest_as_of", return_value="2026-11-25"):
                with patch("engine.leads.event_scan.collect_all") as collect:
                    code = run(public_only=True, use_llm=False, require_chicago_hour=True)
        self.assertEqual(code, 0)
        collect.assert_not_called()

    def test_daily_gate_runs_late_trigger_when_no_digest_today(self):
        fake = datetime(2026, 11, 28, 14, 47, tzinfo=ZoneInfo("America/Chicago"))
        with patch("engine.leads.event_scan.chicago_now", return_value=fake):
            with patch("engine.leads.event_store.digest_as_of", return_value="2026-11-25"):
                with patch(
                    "engine.leads.event_scan.collect_all", side_effect=RuntimeError("collect reached")
                ):
                    with self.assertRaises(RuntimeError):
                        run(public_only=True, use_llm=False, require_chicago_hour=True)

    def test_public_only_skips_authenticated_social(self):
        with patch("engine.leads.event_scan.collect_park_district", return_value=[]):
            with patch("engine.leads.event_scan.collect_dcase_special_events", return_value=[]):
                with patch("engine.leads.event_scan.collect_rss_calendars", return_value=[]):
                    with patch("engine.leads.event_scan.collect_warehouse_cdot", return_value=[]):
                        with patch("engine.leads.event_scan.collect_seed_calendars", return_value=([], [])):
                            with patch(
                                "engine.leads.event_scan.check_park_district_freshness", return_value={}
                            ):
                                with patch("engine.leads.event_scan.collect_social") as social:
                                    social.return_value = ([], [])
                                    collect_all(public_only=True)
        social.assert_called_once_with(authenticated=False)

    def test_freshness_failure_becomes_an_error_note(self):
        with patch("engine.leads.event_scan.collect_park_district", return_value=[]):
            with patch("engine.leads.event_scan.collect_dcase_special_events", return_value=[]):
                with patch("engine.leads.event_scan.collect_rss_calendars", return_value=[]):
                    with patch("engine.leads.event_scan.collect_warehouse_cdot", return_value=[]):
                        with patch("engine.leads.event_scan.collect_seed_calendars", return_value=([], [])):
                            with patch(
                                "engine.leads.event_scan.check_park_district_freshness",
                                side_effect=FetchError("HTTP 503"),
                            ):
                                with patch("engine.leads.event_scan.collect_social", return_value=([], [])):
                                    _, notes = collect_all(public_only=True)
        note = next(n for n in notes if n["source"] == PARK_FRESHNESS_SOURCE)
        self.assertEqual(note["status"], "error")
        self.assertIn("HTTP 503", note["detail"])


class ParkFreshnessTests(unittest.TestCase):
    now = datetime(2026, 11, 29, 21, 0, tzinfo=ZoneInfo("America/Chicago"))
    window_end = date(2027, 3, 29)
    nov_23_load = 1795472375  # 2026-11-23 16:19:35 America/Chicago, the load seen on 2026-11-29

    def test_weekly_load_within_nine_days_is_not_stale(self):
        note = park_freshness_note(self.nov_23_load, "2027-04-15T00:00:00.000", self.now, self.window_end)
        self.assertEqual(note["status"], "ok")
        self.assertEqual(note["age_days"], 6.2)
        self.assertNotIn("detail", note)

    def test_load_older_than_nine_days_is_stale(self):
        later = datetime(2026, 12, 3, 9, 0, tzinfo=ZoneInfo("America/Chicago"))
        note = park_freshness_note(self.nov_23_load, "2027-04-15", later, self.window_end)
        self.assertEqual(note["status"], "stale")
        self.assertIn("last loaded 2026-11-23", note["detail"])

    def test_reservations_ending_before_the_window_are_flagged(self):
        note = park_freshness_note(self.nov_23_load, "2026-12-31T00:00:00.000", self.now, self.window_end)
        self.assertEqual(note["status"], "short_horizon")
        self.assertEqual(note["latest_reservation"], "2026-12-31")
        self.assertIn("88 days before", note["detail"])

    def test_stale_wins_and_both_problems_are_listed(self):
        later = datetime(2026, 12, 3, 9, 0, tzinfo=ZoneInfo("America/Chicago"))
        note = park_freshness_note(self.nov_23_load, "2026-12-31", later, self.window_end)
        self.assertEqual(note["status"], "stale")
        self.assertIn("reservations end 2026-12-31", note["detail"])

    def test_missing_load_time_is_unknown(self):
        note = park_freshness_note(None, None, self.now, self.window_end)
        self.assertEqual(note["status"], "unknown")
        self.assertIsNone(note["latest_reservation"])

    def test_check_reads_portal_metadata_and_latest_reservation(self):
        with patch("engine.collect.event_feeds.get_json") as get_json:
            get_json.side_effect = [
                {"rowsUpdatedAt": self.nov_23_load},
                [{"latest": "2026-12-31T00:00:00.000"}],
            ]
            note = check_park_district_freshness(self.now)
        self.assertEqual(get_json.call_args_list[0].args[0], PARK_META_URL)
        self.assertIn("max%28reservation_start_date%29", get_json.call_args_list[1].args[0])
        self.assertEqual(note["status"], "short_horizon")
        self.assertEqual(note["window_end"], "2027-03-29")


if __name__ == "__main__":
    unittest.main()
