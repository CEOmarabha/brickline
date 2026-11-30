"""Structured event metadata (X10): schema.org JSON-LD, Squarespace lists, iCal organizers, seed calendars."""

from __future__ import annotations

import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from engine.collect import calendars, http
from engine.collect.calendars import (
    FETCHABLE,
    FORMATS,
    PERMISSIONS,
    SEED_CALENDARS,
    SOURCE_TYPES,
    SeedCalendar,
    collect_seed_calendars,
    fetchable_calendars,
)
from engine.collect.event_feeds import parse_ics
from engine.collect.social.listings import parse_eventbrite_page
from engine.collect.social.structured import (
    jsonld_events,
    organization_name,
    region_of,
    squarespace_events,
    to_raw_event,
)
from engine.leads.event_models import chicago_day


def _ld(payload) -> str:
    return f'<script type="application/ld+json">{json.dumps(payload)}</script>'


ITEM_LIST = _ld(
    {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": 1,
                "item": {
                    "@type": "Event",
                    "name": "Winter Vendor Fair",
                    "url": "https://ex.test/e/winter-vendor-fair",
                    "startDate": "2026-12-12T10:00:00-06:00",
                    "endDate": "2026-12-12T16:00:00-06:00",
                    "eventStatus": "https://schema.org/EventScheduled",
                    "location": {
                        "@type": "Place",
                        "name": "Brookfield Community Center",
                        "address": {
                            "@type": "PostalAddress",
                            "streetAddress": "2000 N Calhoun Rd",
                            "addressLocality": "Brookfield",
                            "addressRegion": "WI",
                            "postalCode": "53005",
                        },
                    },
                    "organizer": {"@type": "Organization", "name": "Friends of Brookfield Parks"},
                    "description": "Call for vendors. Questions: jane.doe@example.com or 312-555-0100.",
                },
            },
            {
                "@type": "ListItem",
                "position": 2,
                "item": {
                    "@type": "MusicEvent",
                    "name": "Late Show",
                    "url": "/e/late-show",
                    "startDate": "2026-12-13T03:30:00Z",
                    "location": "Somewhere",
                    "organizer": {"@type": "Person", "name": "Pat Example"},
                    "eventStatus": "EventCancelled",
                },
            },
        ],
    }
)


class JsonLdTests(unittest.TestCase):
    def test_item_list_events_are_normalized(self):
        events = jsonld_events(ITEM_LIST, base_url="https://ex.test/city")
        self.assertEqual(len(events), 2)
        fair, late = events
        self.assertEqual(fair["start"], "2026-12-12")
        self.assertEqual(fair["venue"], "Brookfield Community Center")
        self.assertEqual((fair["city"], fair["state"], fair["postal"]), ("Brookfield", "WI", "53005"))
        self.assertEqual(fair["organizer"], "Friends of Brookfield Parks")
        self.assertEqual(fair["status"], "scheduled")
        self.assertEqual(late["url"], "https://ex.test/e/late-show")
        self.assertEqual(late["status"], "cancelled")

    def test_utc_start_is_dated_in_chicago(self):
        late = jsonld_events(ITEM_LIST)[1]
        self.assertEqual(late["start"], "2026-12-12")
        self.assertEqual(chicago_day("20261213T033000Z"), "2026-12-12")
        self.assertEqual(chicago_day("20261213"), "2026-12-13")
        self.assertEqual(chicago_day("2026-12-13"), "2026-12-13")
        self.assertIsNone(chicago_day("next week"))

    def test_graph_and_single_event_pages(self):
        page = _ld(
            {"@graph": [{"@type": "WebPage"}, {"@type": "Event", "name": "Fest", "startDate": "2027-01-02"}]}
        )
        page += "<script type='application/ld+json'>{not json</script>"
        self.assertEqual([e["name"] for e in jsonld_events(page)], ["Fest"])

    def test_person_organizer_is_withheld(self):
        late = jsonld_events(ITEM_LIST)[1]
        self.assertIsNone(late["organizer"])
        self.assertTrue(late["organizer_withheld"])

    def test_organization_filter(self):
        self.assertEqual(organization_name("Eventora LLC"), "Eventora LLC")
        self.assertEqual(organization_name({"name": "St. Benedict Parish"}), "St. Benedict Parish")
        self.assertEqual(
            organization_name([{"name": "Jane Smith"}, {"name": "City of Gary"}]), "City of Gary"
        )
        self.assertIsNone(organization_name("Jane Smith"))
        self.assertIsNone(organization_name({"@type": "Person", "name": "Smith Events"}))
        self.assertIsNone(organization_name(None))

    def test_raw_event_strips_contacts_and_carries_host(self):
        fair = jsonld_events(ITEM_LIST)[0]
        item = to_raw_event(
            fair, source="calendar:test", fallback_url="https://ex.test/city", region="chicagoland"
        )
        self.assertEqual(item.region, "milwaukee")
        self.assertEqual(item.host_org, "Friends of Brookfield Parks")
        self.assertNotIn("jane.doe@example.com", item.text)
        self.assertNotIn("555-0100", item.text)
        self.assertTrue(item.extra["structured"])
        self.assertEqual(item.extra["street"], "2000 N Calhoun Rd")

    def test_private_host_keeps_no_street_address(self):
        event = {
            "name": "Yard Sale",
            "start": "2026-12-05",
            "venue": "1234 W Example Ave, Chicago, IL",
            "street": "1234 W Example Ave",
            "city": "Chicago",
            "state": "IL",
            "organizer": None,
            "organizer_withheld": True,
        }
        item = to_raw_event(event, source="calendar:hn", fallback_url="https://ex.test/")
        self.assertIsNone(item.venue)
        self.assertNotIn("street", item.extra)
        self.assertNotIn("1234", item.text)
        self.assertEqual((item.city, item.region), ("Chicago", "chicagoland"))
        own = to_raw_event(event, source="calendar:venue", fallback_url="https://ex.test/", org_calendar=True)
        self.assertEqual(own.extra["street"], "1234 W Example Ave")

    def test_region_from_address(self):
        self.assertEqual(region_of({"city": "Gary"}), "nw_indiana")
        self.assertEqual(region_of({"state": "IL"}, "milwaukee"), "chicagoland")
        self.assertEqual(region_of({"postal": "53212"}), "milwaukee")
        self.assertIsNone(region_of({"city": "Memphis", "state": "TN"}, "chicagoland"))
        self.assertEqual(region_of({}, "chicagoland"), "chicagoland")


SQUARESPACE = """
<article class="eventlist-event eventlist-event--upcoming eventlist-event--hasimg">
  <h1 class="eventlist-title"><a href="/events/holiday-market-and-cookie-sale-2026" class="eventlist-title-link">
    Holiday Market &amp; Cookie Sale</a></h1>
  <time class="event-date" datetime="2026-12-20">Sunday, December 20, 2026</time>
  <ul><li class="eventlist-meta-item eventlist-meta-address event-meta-item">Falcon Hall
    <a href="http://maps.google.com?q=801 East Clarke Street Milwaukee, WI, 53212 United States"
       class="eventlist-meta-address-maplink" target="_blank">(map)</a></li></ul>
  <div class="eventlist-excerpt"><p>Vendors wanted.</p></div>
</article>
<article class="eventlist-event eventlist-event--upcoming">
  <a href="/laporte-events/civic" class="eventlist-title-link">Christmas at the Civic</a>
  <time class="event-date" datetime="2026-12-05">Dec 5</time>
  <time class="event-date" datetime="2026-12-06">Dec 6</time>
  <li class="eventlist-meta-address">Civic Auditorium
    <a href="http://maps.google.com?q=1001 Ridge Street La Porte, IN, 46350 United States">(map)</a></li>
</article>
<article class="eventlist-event eventlist-event--past">
  <a href="/events/old" class="eventlist-title-link">Old</a>
  <time class="event-date" datetime="2025-01-01">Jan 1</time>
</article>
"""


class SquarespaceTests(unittest.TestCase):
    def test_upcoming_events_with_address(self):
        events = squarespace_events(
            SQUARESPACE, base_url="https://www.falconbowlmke.com/events", city_hint="La Porte"
        )
        self.assertEqual(
            [e["name"] for e in events], ["Holiday Market & Cookie Sale", "Christmas at the Civic"]
        )
        market, civic = events
        self.assertEqual(
            market["url"], "https://www.falconbowlmke.com/events/holiday-market-and-cookie-sale-2026"
        )
        self.assertEqual(market["start"], "2026-12-20")
        self.assertEqual(
            (market["venue"], market["city"], market["state"]), ("Falcon Hall", "Milwaukee", "WI")
        )
        self.assertEqual(market["street"], "801 East Clarke Street")
        self.assertEqual((civic["start"], civic["end"]), ("2026-12-05", "2026-12-06"))
        self.assertEqual((civic["city"], civic["street"]), ("La Porte", "1001 Ridge Street"))
        self.assertEqual(region_of(civic), "nw_indiana")


ICS = "\r\n".join(
    [
        "BEGIN:VCALENDAR",
        "BEGIN:VEVENT",
        "SUMMARY:Holiday Gift Fair",
        "DTSTART;TZID=America/Chicago:20261206T090000",
        "LOCATION:Boerner Botanical Gardens\\, Hales Corners",
        'ORGANIZER;CN="Friends of Boerner Botanical Gardens":MAILTO:office@example.org',
        "END:VEVENT",
        "BEGIN:VEVENT",
        "SUMMARY:Evening Talk",
        "DTSTART:20261201T020000Z",
        "ORGANIZER;CN=Jane Smith:MAILTO:jane@example.com",
        "STATUS:CANCELLED",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
)


class IcsTests(unittest.TestCase):
    def test_organizer_name_without_address(self):
        fair, talk = parse_ics(ICS)
        self.assertEqual(fair["organizer"], "Friends of Boerner Botanical Gardens")
        self.assertEqual(fair["start"], "2026-12-06")
        self.assertEqual(fair["location"], "Boerner Botanical Gardens, Hales Corners")
        self.assertEqual(talk["start"], "2026-11-30")
        self.assertEqual(talk["status"], "cancelled")
        self.assertNotIn("example", json.dumps([fair, talk]))

    def test_ical_calendar_withholds_personal_organizer(self):
        cal = SeedCalendar(
            key="t",
            name="T",
            source_type="venue",
            url="https://ex.test/events/?ical=1",
            permission="allowed",
            basis="test",
            format="ical",
            region="milwaukee",
            fetch=True,
        )
        fair, talk = calendars.parse_calendar(cal, ICS)
        self.assertEqual(fair.host_org, "Friends of Boerner Botanical Gardens")
        self.assertEqual(fair.region, "milwaukee")
        self.assertIsNone(talk.host_org)
        self.assertTrue(talk.extra["organizer_withheld"])
        self.assertEqual(talk.status, "cancelled")


EB_PAGE = (
    '<a href="https://www.eventbrite.com/e/holiday-vendor-market-tickets-111?aff=ebdssbdestsearch">a</a>'
    '<a href="https://www.eventbrite.com/e/no-markup-show-tickets-222">b</a>'
    + _ld(
        {
            "@type": "ItemList",
            "itemListElement": [
                {
                    "@type": "ListItem",
                    "item": {
                        "@type": "Event",
                        "name": "Chicago Holiday Vendor Market",
                        "url": "https://www.eventbrite.com/e/holiday-vendor-market-tickets-111",
                        "startDate": "2026-12-04",
                        "location": {
                            "@type": "Place",
                            "name": "Navy Pier",
                            "address": {"addressLocality": "Chicago", "addressRegion": "IL"},
                        },
                    },
                },
                {
                    "@type": "ListItem",
                    "item": {
                        "@type": "Event",
                        "name": "Only In Markup",
                        "url": "https://www.eventbrite.com/e/only-in-markup-tickets-333",
                        "startDate": "2026-12-11",
                        "location": {"@type": "Place", "name": "Hall"},
                    },
                },
            ],
        }
    )
)


class EventbriteTests(unittest.TestCase):
    def test_city_page_json_ld_dates_cards(self):
        rows = parse_eventbrite_page(
            EB_PAGE,
            source_url="https://www.eventbrite.com/d/il--chicago/events/",
            region="chicagoland",
            city="Chicago",
        )
        by_title = {r.title: r for r in rows}
        self.assertEqual(len(rows), 3)
        market = by_title["Chicago Holiday Vendor Market"]
        self.assertEqual(
            (market.start, market.venue, market.region), ("2026-12-04", "Navy Pier", "chicagoland")
        )
        self.assertEqual(market.source_url, "https://www.eventbrite.com/e/holiday-vendor-market-tickets-111")
        self.assertEqual(by_title["Only In Markup"].start, "2026-12-11")
        self.assertIsNone(by_title["No Markup Show"].start)

    def test_markdown_page_keeps_slug_titles(self):
        rows = parse_eventbrite_page(
            "[x](https://www.eventbrite.com/e/grant-park-fest-tickets-9)",
            source_url="https://www.eventbrite.com/d/il--chicago/events/",
            region="chicagoland",
            city="Chicago",
        )
        self.assertEqual([(r.title, r.start) for r in rows], [("Grant Park Fest", None)])


class SeedListTests(unittest.TestCase):
    def test_entries_are_well_formed(self):
        keys = [c.key for c in SEED_CALENDARS]
        self.assertEqual(len(keys), len(set(keys)))
        for cal in SEED_CALENDARS:
            self.assertIn(cal.permission, PERMISSIONS, cal.key)
            self.assertIn(cal.source_type, SOURCE_TYPES, cal.key)
            self.assertTrue(cal.basis and cal.checked, cal.key)
            self.assertTrue(cal.url.startswith("https://"), cal.key)
            if cal.fetch:
                self.assertIn(cal.permission, FETCHABLE, cal.key)
                self.assertIn(cal.format, FORMATS, cal.key)
                self.assertIsNotNone(cal.region, cal.key)

    def test_restricted_blocked_and_excluded_are_never_fetched(self):
        fetched = {c.key for c in fetchable_calendars()}
        for cal in SEED_CALENDARS:
            if cal.permission not in FETCHABLE:
                self.assertNotIn(cal.key, fetched)
        for key in ("eventeny", "markets_for_makers", "sullivan_hs", "eventbrite_city_pages", "linkedin"):
            self.assertNotIn(key, fetched)
        self.assertFalse(any("linkedin.com" in c.url for c in fetchable_calendars()))

    def test_covers_the_source_types_in_omars_list(self):
        types = {c.source_type for c in SEED_CALENDARS}
        for wanted in ("school", "parish", "chamber", "venue", "vendor_platform", "aggregator"):
            self.assertIn(wanted, types)
        names = " ".join(c.name.lower() for c in SEED_CALENDARS)
        for platform in ("eventeny", "markets for makers", "happeningnext", "hometown vendor market"):
            self.assertIn(platform, names)


class _Resp:
    def __init__(self, body: bytes):
        self._body = body
        self.status = 200

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class CollectorTests(unittest.TestCase):
    def setUp(self):
        http._robots_rules.cache_clear()
        http.reset_request_stats()

    def tearDown(self):
        http._robots_rules.cache_clear()

    def _cal(self, key, url, fmt):
        return SeedCalendar(
            key=key,
            name=key,
            source_type="venue",
            url=url,
            permission="no_stated_restriction",
            basis="test",
            format=fmt,
            region="chicagoland",
            fetch=True,
        )

    def test_collects_allowed_and_skips_disallowed_at_fetch_time(self):
        cals = (
            self._cal("a", "https://a.test/events", "jsonld"),
            self._cal("b", "https://b.test/events", "jsonld"),
            self._cal("c", "https://a.test/cal.ics", "ical"),
            SeedCalendar(
                key="r",
                name="r",
                source_type="vendor_platform",
                url="https://r.test/",
                permission="restricted",
                basis="terms",
            ),
        )
        robots = {
            "https://a.test/robots.txt": b"User-agent: *\nAllow: /\n",
            "https://b.test/robots.txt": b"User-agent: BricklineResearchBot\nDisallow: /\n",
        }
        bodies = {"https://a.test/events": ITEM_LIST.encode(), "https://a.test/cal.ics": ICS.encode()}
        seen: list[str] = []

        def fake_urlopen(req, timeout):
            url = req.full_url
            seen.append(url)
            if url in robots:
                return _Resp(robots[url])
            if url in bodies:
                return _Resp(bodies[url])
            raise urllib.error.HTTPError(url, 404, "nf", {}, io.BytesIO(b""))

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            items, notes = collect_seed_calendars(cals)
        by_source = {n["source"]: n for n in notes}
        self.assertEqual(by_source["calendar:a"]["count"], 2)
        self.assertEqual(by_source["calendar:c"]["count"], 2)
        self.assertEqual(by_source["calendar:b"]["status"], "skipped")
        self.assertEqual(by_source["calendar:r"]["status"], "not_collected")
        self.assertEqual(len(items), 4)
        self.assertNotIn("https://b.test/events", seen)
        self.assertFalse(any(u.startswith("https://r.test") for u in seen))
        self.assertEqual(seen.count("https://a.test/robots.txt"), 1)

    def test_fetch_error_is_a_note(self):
        cals = (self._cal("x", "https://x.test/events", "jsonld"),)

        def fake_urlopen(req, timeout):
            if req.full_url.endswith("robots.txt"):
                raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, io.BytesIO(b""))
            raise urllib.error.HTTPError(req.full_url, 403, "no", {}, io.BytesIO(b""))

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            items, notes = collect_seed_calendars(cals)
        self.assertEqual(items, [])
        self.assertEqual(notes[0]["status"], "error")


if __name__ == "__main__":
    unittest.main()
