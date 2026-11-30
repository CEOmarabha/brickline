"""Seed list of public event calendars (schools, parishes, chambers, venues, vendor-application
platforms, aggregators) and a collector for the ones whose robots.txt and terms permit collection.

Each entry records the D-032 check made when it was added. Only entries with `fetch=True` are
requested; robots.txt is re-checked at fetch time, so a later Disallow turns the entry into a skip.
The rest stay listed so the scan's notes say why a known source is not collected.
"""

from __future__ import annotations

import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import urlsplit

from engine.collect.event_feeds import parse_ics
from engine.collect.http import FetchError, get_text, robots_allowed
from engine.collect.social.structured import (
    jsonld_events,
    organization_name,
    region_of,
    squarespace_events,
    to_raw_event,
)
from engine.leads.event_models import RawEvent

CHECKED = "2026-11-29"
FORMATS = ("jsonld", "ical", "squarespace")
# "allowed": robots.txt allows us and the terms permit reading public pages.
# "no_stated_restriction": robots.txt missing or allowing, and no terms page restricting automated access.
FETCHABLE = ("allowed", "no_stated_restriction")
# "manual": no machine-readable events; terms not reviewed because nothing is collected.
PERMISSIONS = FETCHABLE + ("manual", "restricted", "blocked", "excluded")
SOURCE_TYPES = (
    "aggregator",
    "vendor_platform",
    "venue",
    "park_district",
    "chamber",
    "school",
    "parish",
    "organizer",
    "visitor_bureau",
    "professional_network",
)


@dataclass(frozen=True)
class SeedCalendar:
    key: str
    name: str
    source_type: str
    url: str
    permission: str
    basis: str
    format: str | None = None
    region: str | None = None
    city: str | None = None
    fetch: bool = False
    audit: tuple[str, ...] = ()
    checked: str = CHECKED


def _hn(slug: str, city: str, region: str, audit: tuple[str, ...] = ()) -> SeedCalendar:
    return SeedCalendar(
        key=f"happeningnext_{slug.replace('-', '_')}",
        name=f"happeningnext {city}",
        source_type="aggregator",
        url=f"https://happeningnext.com/{slug}",
        permission="no_stated_restriction",
        basis="robots.txt 404 (none); no terms page found; city page carries schema.org Event JSON-LD",
        format="jsonld",
        region=region,
        city=city,
        fetch=True,
        audit=audit,
    )


SEED_CALENDARS: tuple[SeedCalendar, ...] = (
    _hn("chicago", "Chicago", "chicagoland"),
    _hn("naperville", "Naperville", "chicagoland", ("13",)),
    _hn("aurora-il", "Aurora", "chicagoland"),
    _hn("milwaukee", "Milwaukee", "milwaukee"),
    _hn("brookfield", "Brookfield", "milwaukee", ("7",)),
    _hn("racine", "Racine", "milwaukee"),
    _hn("gary-in", "Gary", "nw_indiana"),
    _hn("valparaiso", "Valparaiso", "nw_indiana"),
    SeedCalendar(
        key="happeningnext_huntington_in",
        name="happeningnext Huntington IN",
        source_type="aggregator",
        url="https://happeningnext.com/huntington-in",
        permission="no_stated_restriction",
        basis="as other happeningnext pages; not fetched until Omar says whether Huntington IN is in region",
        format="jsonld",
        audit=("10",),
    ),
    SeedCalendar(
        key="boerner_gardens",
        name="Boerner Botanical Gardens",
        source_type="venue",
        url="https://boernerbotanicalgardens.org/events/?ical=1",
        permission="no_stated_restriction",
        basis="robots.txt allows /events/; no terms page linked; The Events Calendar iCal export",
        format="ical",
        region="milwaukee",
        city="Hales Corners",
        fetch=True,
        audit=("26",),
    ),
    SeedCalendar(
        key="wheaton_park_district",
        name="Wheaton Park District",
        source_type="park_district",
        url="https://wheatonparkdistrict.com/events/?ical=1",
        permission="no_stated_restriction",
        basis="robots.txt allows /events/; no terms page linked; iCal export",
        format="ical",
        region="chicagoland",
        city="Wheaton",
        fetch=True,
    ),
    SeedCalendar(
        key="oprf_chamber",
        name="Oak Park-River Forest Chamber of Commerce",
        source_type="chamber",
        url="https://www.oprfchamber.org/calendar.ics",
        permission="no_stated_restriction",
        basis="robots.txt allows /calendar.ics; site links a privacy policy only; published iCal feed",
        format="ical",
        region="chicagoland",
        city="Oak Park",
        fetch=True,
    ),
    SeedCalendar(
        key="arlington_heights_parks",
        name="Arlington Heights Park District",
        source_type="park_district",
        url="https://www.ahpd.org/events/",
        permission="no_stated_restriction",
        basis="robots.txt allows /events/; no terms page linked (privacy policy only); Event JSON-LD",
        format="jsonld",
        region="chicagoland",
        city="Arlington Heights",
        fetch=True,
    ),
    SeedCalendar(
        key="dupage_county_fair",
        name="DuPage County Fair",
        source_type="venue",
        url="https://www.dupagecountyfair.org/events",
        permission="no_stated_restriction",
        basis="robots.txt allows /events; no terms page linked; Event JSON-LD",
        format="jsonld",
        region="chicagoland",
        city="Wheaton",
        fetch=True,
    ),
    SeedCalendar(
        key="falcon_bowl",
        name="Falcon Bowl",
        source_type="venue",
        url="https://www.falconbowlmke.com/events",
        permission="no_stated_restriction",
        basis="Squarespace robots.txt allows /events; no terms page linked; event-list markup",
        format="squarespace",
        region="milwaukee",
        city="Milwaukee",
        fetch=True,
        audit=("19",),
    ),
    SeedCalendar(
        key="inclusive_bean",
        name="The Inclusive Bean",
        source_type="organizer",
        url="https://www.theinclusivebean.org/events",
        permission="no_stated_restriction",
        basis="Squarespace robots.txt allows /events; no terms page linked; event-list markup",
        format="squarespace",
        region="milwaukee",
        city="Racine",
        fetch=True,
        audit=("20",),
    ),
    SeedCalendar(
        key="laporte_lakeside",
        name="Visit La Porte Lakeside",
        source_type="visitor_bureau",
        url="https://laportelakeside.com/laporte-events",
        permission="no_stated_restriction",
        basis="Squarespace robots.txt allows /laporte-events; no terms page linked; event-list markup",
        format="squarespace",
        region="nw_indiana",
        city="La Porte",
        fetch=True,
        audit=("18",),
    ),
    SeedCalendar(
        key="niec_elkhart",
        name="Northern Indiana Event Center (RV/MH Hall of Fame)",
        source_type="venue",
        url="https://www.thervmhhalloffame.org/events/?ical=1",
        permission="no_stated_restriction",
        basis="robots.txt allows; iCal export; not fetched until Omar says whether Elkhart IN is in region",
        format="ical",
        audit=("2",),
    ),
    SeedCalendar(
        key="eventeny",
        name="Eventeny",
        source_type="vendor_platform",
        url="https://www.eventeny.com/events/",
        permission="restricted",
        basis="Acceptable Use Policy bars access other than its public interfaces, "
        "naming scraping, spidering and crawling",
        audit=("14",),
    ),
    SeedCalendar(
        key="markets_for_makers",
        name="Markets for Makers",
        source_type="vendor_platform",
        url="https://www.marketsformakers.com/events",
        permission="blocked",
        basis="robots.txt answers 403 (treated as no crawl)",
        audit=("3",),
    ),
    SeedCalendar(
        key="hometown_vendor_market",
        name="Hometown Vendor Market",
        source_type="vendor_platform",
        url="https://hometownvendormarket.com/events/",
        permission="manual",
        basis="robots.txt allows; pages carry no Event JSON-LD or iCal; manual review",
        audit=("4", "24"),
    ),
    SeedCalendar(
        key="crowdfame",
        name="CrowdFame",
        source_type="vendor_platform",
        url="https://www.crowdfame.com/",
        permission="manual",
        basis="event pages are a JavaScript app with no structured data; manual review",
        audit=("11",),
    ),
    SeedCalendar(
        key="eventbrite_city_pages",
        name="Eventbrite city pages",
        source_type="aggregator",
        url="https://www.eventbrite.com/d/il--chicago/events/",
        permission="restricted",
        basis="robots.txt allows /d/ city pages; ToS §13 forbids scraping and automated extraction. "
        "Collected by listings.collect_eventbrite pending Omar's decision; not fetched here",
        audit=("6", "12", "16", "17"),
    ),
    SeedCalendar(
        key="sullivan_hs",
        name="Sullivan High School (CPS)",
        source_type="school",
        url="https://sullivanhs.org/apps/events/",
        permission="blocked",
        basis="robots.txt disallows our user agent",
        audit=("5",),
    ),
    SeedCalendar(
        key="gary_csc",
        name="Gary Community School Corporation",
        source_type="school",
        url="https://www.garycsc.k12.in.us/events",
        permission="manual",
        basis="robots.txt allows; events are news articles without structured data; manual review",
        audit=("1",),
    ),
    SeedCalendar(
        key="st_benedict_parish",
        name="St. Benedict Parish, Chicago",
        source_type="parish",
        url="https://parish.stbenedict.com/parish-news-blog",
        permission="manual",
        basis="robots.txt allows; announcements are blog posts without Event markup; manual review",
        audit=("21",),
    ),
    SeedCalendar(
        key="olmc_chicago",
        name="Our Lady of Mount Carmel, Chicago",
        source_type="parish",
        url="https://ourlmc.org/events/",
        permission="manual",
        basis="robots.txt allows; no Event JSON-LD or iCal; manual review",
        audit=("23",),
    ),
    SeedCalendar(
        key="dank_haus",
        name="DANK Haus German American Cultural Center",
        source_type="venue",
        url="https://www.dankhaus.com/events",
        permission="manual",
        basis="robots.txt allows; event pages have no structured data; manual review",
        audit=("22",),
    ),
    SeedCalendar(
        key="valpo_ymca",
        name="Valparaiso Family YMCA",
        source_type="organizer",
        url="https://www.valpoymca.org/events",
        permission="manual",
        basis="robots.txt allows; no structured data; manual review",
        audit=("25",),
    ),
    SeedCalendar(
        key="your_hometown_events",
        name="Your Hometown Events",
        source_type="organizer",
        url="https://www.yourhometownevents.com/santamarket/",
        permission="manual",
        basis="robots.txt allows; single event page without structured data; manual review",
        audit=("15",),
    ),
    SeedCalendar(
        key="linkedin",
        name="LinkedIn",
        source_type="professional_network",
        url="https://www.linkedin.com/",
        permission="excluded",
        basis="LinkedIn's User Agreement forbids scraping; out of scope by the brief. Manual entry only",
        audit=("9",),
    ),
)


def fetchable_calendars(calendars: tuple[SeedCalendar, ...] = SEED_CALENDARS) -> list[SeedCalendar]:
    return [c for c in calendars if c.fetch and c.permission in FETCHABLE and c.format in FORMATS]


def parse_calendar(cal: SeedCalendar, body: str) -> list[RawEvent]:
    source = f"calendar:{cal.key}"
    extra = {"calendar": cal.key, "calendar_type": cal.source_type}
    org_calendar = cal.source_type not in ("aggregator", "vendor_platform")
    if cal.format == "ical":
        out = []
        for ev in parse_ics(body):
            organizer = organization_name(ev.get("organizer"))
            event = {
                "name": ev.get("summary"),
                "start": ev.get("start"),
                "end": ev.get("end"),
                "url": ev.get("url"),
                "venue": ev.get("location"),
                "description": ev.get("description"),
                "organizer": organizer,
                "organizer_withheld": bool(ev.get("organizer")) and organizer is None,
                "status": "cancelled" if ev.get("status") == "cancelled" else None,
            }
            out.append(
                to_raw_event(
                    event,
                    source=source,
                    fallback_url=cal.url,
                    region=cal.region,
                    city=cal.city,
                    extra=extra,
                    org_calendar=org_calendar,
                )
            )
        return out
    events = (
        jsonld_events(body, base_url=cal.url)
        if cal.format == "jsonld"
        else squarespace_events(body, base_url=cal.url, city_hint=cal.city)
    )
    return [
        to_raw_event(
            e,
            source=source,
            fallback_url=cal.url,
            region=region_of(e, cal.region),
            city=cal.city,
            extra=extra,
            org_calendar=org_calendar,
        )
        for e in events
    ]


def _collect_host(calendars: list[SeedCalendar]) -> list[tuple[SeedCalendar, list[RawEvent], dict]]:
    results = []
    for cal in calendars:
        started = time.monotonic()
        note: dict = {"source": f"calendar:{cal.key}", "type": cal.source_type}
        if not robots_allowed(cal.url):
            note.update(status="skipped", detail="robots.txt disallows at fetch time")
            results.append((cal, [], note))
            continue
        try:
            body = get_text(cal.url, timeout=30, attempts=2)
        except FetchError as exc:
            note.update(status="error", detail=str(exc)[:200])
            results.append((cal, [], note))
            continue
        items = parse_calendar(cal, body)
        note.update(
            status="ok" if items else "empty",
            count=len(items),
            seconds=round(time.monotonic() - started, 3),
        )
        results.append((cal, items, note))
    return results


def collect_seed_calendars(
    calendars: tuple[SeedCalendar, ...] = SEED_CALENDARS, *, max_hosts: int = 8
) -> tuple[list[RawEvent], list[dict]]:
    """Fetch every permitted seed calendar: hosts in parallel, one request at a time per host."""
    by_host: dict[str, list[SeedCalendar]] = defaultdict(list)
    for cal in fetchable_calendars(calendars):
        by_host[urlsplit(cal.url).netloc].append(cal)
    items: list[RawEvent] = []
    notes: list[dict] = []
    if by_host:
        with ThreadPoolExecutor(max_workers=min(max_hosts, len(by_host))) as pool:
            for results in pool.map(_collect_host, by_host.values()):
                for _, found, note in results:
                    items.extend(found)
                    notes.append(note)
    fetched = {c.key for c in fetchable_calendars(calendars)}
    for cal in calendars:
        if cal.key not in fetched:
            notes.append(
                {
                    "source": f"calendar:{cal.key}",
                    "type": cal.source_type,
                    "status": "not_collected",
                    "permission": cal.permission,
                    "detail": cal.basis,
                }
            )
    return items, notes
