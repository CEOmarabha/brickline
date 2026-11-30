"""Structured event metadata from public pages: schema.org Event JSON-LD and Squarespace event lists.

Pure parsers (no network). Every collector that reads a public calendar page shares them, so
dates, venues and organizers come from the page's own markup instead of URL slugs.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any
from urllib.parse import urljoin

from engine.collect.social.config import REGIONS
from engine.leads.event_models import RawEvent, chicago_day, strip_personal_contacts

JSONLD_RE = re.compile(r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.I | re.S)
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
STATUS_WORDS = {
    "eventcancelled": "cancelled",
    "eventpostponed": "postponed",
    "eventrescheduled": "rescheduled",
    "eventmovedonline": "moved_online",
    "eventscheduled": "scheduled",
}
# Organizer names ship in public web/data files, so only names that read as an organization are kept;
# a bare personal name ("Jane Smith Events" passes, "Jane Smith" does not) is withheld.
ORG_WORDS = re.compile(
    r"\b(inc|llc|l\.l\.c|ltd|co|corp|company|corporation|foundation|association|assn|society|club|"
    r"league|council|chamber|church|parish|cathedral|temple|mosque|synagogue|ministr(?:y|ies)|school|"
    r"academy|college|university|district|city|village|town|county|state|government|department|"
    r"library|museum|garden|gardens|park|parks|center|centre|hall|haus|theat(?:er|re)|arena|"
    r"stadium|fairgrounds|market|markets|events?|entertainment|productions?|promotions?|presents|"
    r"group|collective|alliance|network|coalition|union|fraternity|sorority|chapter|lodge|post|"
    r"brewing|brewery|distillery|distilling|winery|bar|pub|tavern|restaurant|cafe|coffee|bakery|"
    r"studio|studios|gallery|shop|boutique|hotel|inn|ymca|ywca|nonprofit|non-profit|organization|"
    r"committee|team|crew|band|orchestra|choir|fest|festival|expo|bowl|lanes|bazaar|"
    r"chicago|milwaukee|indiana|illinois|wisconsin)\b|&|\bof\b",
    re.I,
)


def jsonld_blocks(page: str) -> list[Any]:
    """Every parseable application/ld+json block on a page."""
    out: list[Any] = []
    for raw in JSONLD_RE.findall(page or ""):
        try:
            out.append(json.loads(raw.strip()))
        except (json.JSONDecodeError, ValueError):
            continue
    return out


def _walk(node: Any):
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, list):
            stack.extend(reversed(cur))
        elif isinstance(cur, dict):
            yield cur
            for key in ("@graph", "itemListElement", "item", "subEvent", "mainEntity"):
                if key in cur and isinstance(cur[key], (dict, list)):
                    stack.append(cur[key])


def _is_event(node: dict) -> bool:
    types = node.get("@type")
    types = types if isinstance(types, list) else [types]
    return any(isinstance(t, str) and t.lower().endswith("event") for t in types)


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, list):
        value = next((v for v in value if v), None)
        return _text(value)
    if isinstance(value, dict):
        return _text(value.get("name"))
    text = re.sub(r"<[^>]+>", " ", html.unescape(str(value)))
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def _day(value: Any) -> str | None:
    text = _text(value)
    if text and DAY_RE.match(text):
        return chicago_day(text)
    return None


def _place(location: Any) -> dict[str, str | None]:
    if isinstance(location, list):
        location = next((x for x in location if isinstance(x, dict)), None)
    if not isinstance(location, dict):
        return {"venue": _text(location), "street": None, "city": None, "state": None, "postal": None}
    address = location.get("address")
    street = city = state = postal = None
    if isinstance(address, dict):
        street = _text(address.get("streetAddress"))
        city = _text(address.get("addressLocality"))
        state = _text(address.get("addressRegion"))
        postal = _text(address.get("postalCode"))
    elif address:
        street = _text(address)
    venue = _text(location.get("name"))
    if (location.get("@type") or "").lower() == "virtuallocation":
        venue = venue or "online"
    return {"venue": venue, "street": street, "city": city, "state": state, "postal": postal}


def organization_name(value: Any) -> str | None:
    """An organizer's name when it reads as an organization; None for what may be a private person."""
    if isinstance(value, list):
        for item in value:
            name = organization_name(item)
            if name:
                return name
        return None
    if isinstance(value, dict) and (value.get("@type") or "").lower() == "person":
        return None
    name = _text(value)
    if not name or len(name) > 120:
        return None
    if ORG_WORDS.search(name):
        return name
    return None


def _status(value: Any) -> str | None:
    text = (_text(value) or "").rsplit("/", 1)[-1].lower()
    return STATUS_WORDS.get(text)


def jsonld_events(page: str, *, base_url: str = "") -> list[dict[str, Any]]:
    """Normalized schema.org Event nodes on a page (ItemList, @graph and single-Event pages)."""
    seen: set[tuple] = set()
    out: list[dict[str, Any]] = []
    for block in jsonld_blocks(page):
        for node in _walk(block):
            if not _is_event(node):
                continue
            name = _text(node.get("name"))
            start = _day(node.get("startDate"))
            url = _text(node.get("url"))
            url = urljoin(base_url, url) if url else None
            key = (url or "", name or "", start or "")
            if key in seen or not (name or url):
                continue
            seen.add(key)
            out.append(
                {
                    "name": name,
                    "start": start,
                    "end": _day(node.get("endDate")),
                    "start_raw": _text(node.get("startDate")),
                    "url": url,
                    **_place(node.get("location")),
                    "organizer": organization_name(node.get("organizer")),
                    "organizer_withheld": bool(node.get("organizer"))
                    and organization_name(node.get("organizer")) is None,
                    "status": _status(node.get("eventStatus")),
                    "description": _text(node.get("description")),
                }
            )
    return out


SQS_ARTICLE_RE = re.compile(
    r"<article[^>]*class=\"[^\"]*eventlist-event--upcoming[^\"]*\"[^>]*>(.*?)</article>", re.S | re.I
)
SQS_TITLE_RE = re.compile(
    r"<a[^>]*href=\"([^\"]+)\"[^>]*class=\"[^\"]*eventlist-title-link[^\"]*\"[^>]*>(.*?)</a>", re.S | re.I
)
SQS_DATE_RE = re.compile(r"<time[^>]*class=\"event-date\"[^>]*datetime=\"(\d{4}-\d{2}-\d{2})\"", re.I)
SQS_ADDRESS_RE = re.compile(
    r"<li[^>]*eventlist-meta-address[^>]*>(.*?)(?:<a[^>]*maps\.google\.com\?q=([^\"]*)\"[^>]*>.*?</a>)?\s*</li>",
    re.S | re.I,
)
SQS_EXCERPT_RE = re.compile(r"<div class=\"eventlist-excerpt\">(.*?)</div>", re.S | re.I)
ADDRESS_TAIL_RE = re.compile(r"(?P<city>[A-Za-z0-9 .'\-]+),\s*(?P<state>[A-Z]{2})\b,?\s*(?P<postal>\d{5})?")
KNOWN_PLACES = sorted((p for places in REGIONS.values() for p in places), key=len, reverse=True)


def _split_street_city(line: str, city_hint: str | None = None) -> tuple[str | None, str | None]:
    """Squarespace map links read "801 East Clarke Street Milwaukee": no comma between street and city."""
    line = re.sub(r"\s+", " ", line).strip()
    for place in ([city_hint] if city_hint else []) + KNOWN_PLACES:
        if line.lower().endswith(" " + place.lower()) or line.lower() == place.lower():
            return line[: -len(place)].strip() or None, place
    head, _, last = line.rpartition(" ")
    return head or None, last or None


def squarespace_events(page: str, *, base_url: str, city_hint: str | None = None) -> list[dict[str, Any]]:
    """Upcoming events from a Squarespace event-collection page (one request covers the list).

    `city_hint` is the calendar's own town, tried first when splitting street from city.
    """
    out: list[dict[str, Any]] = []
    for article in SQS_ARTICLE_RE.findall(page or ""):
        title = SQS_TITLE_RE.search(article)
        if not title:
            continue
        dates = SQS_DATE_RE.findall(article)
        venue = city = state = postal = street = None
        addr = SQS_ADDRESS_RE.search(article)
        if addr:
            venue = _text(addr.group(1))
            maps_q = html.unescape(addr.group(2) or "")
            tail = ADDRESS_TAIL_RE.search(maps_q)
            if tail:
                state, postal = tail.group("state"), tail.group("postal")
                street, city = _split_street_city(maps_q[: tail.end("city")], city_hint)
        excerpt = SQS_EXCERPT_RE.search(article)
        out.append(
            {
                "name": _text(title.group(2)),
                "start": dates[0] if dates else None,
                "end": dates[-1] if len(dates) > 1 else None,
                "start_raw": dates[0] if dates else None,
                "url": urljoin(base_url, html.unescape(title.group(1))),
                "venue": venue,
                "street": street,
                "city": city,
                "state": state,
                "postal": postal,
                "organizer": None,
                "organizer_withheld": False,
                "status": None,
                "description": _text(excerpt.group(1)) if excerpt else None,
            }
        )
    return out


def region_of(event: dict[str, Any], default: str | None = None) -> str | None:
    """Region from the event's own city/state/postal code, else the calendar's default."""
    city = (event.get("city") or "").strip()
    state = (event.get("state") or "").strip().upper()
    postal = (event.get("postal") or "").strip()
    for region, places in REGIONS.items():
        if city and any(p.upper() == city.upper() for p in places):
            return region
    if state in {"IL", "ILLINOIS"} or postal.startswith(("600", "601", "602", "603", "604", "605", "606")):
        return "chicagoland"
    if state in {"WI", "WISCONSIN"} or postal.startswith(("530", "531", "532")):
        return "milwaukee"
    if state in {"IN", "INDIANA"} or postal.startswith(("463", "464")):
        return "nw_indiana"
    if len(state) == 2 or (postal[:5].isdigit() and len(postal) >= 5):
        return None
    return default


def to_raw_event(
    event: dict[str, Any],
    *,
    source: str,
    fallback_url: str,
    region: str | None = None,
    city: str | None = None,
    extra: dict[str, Any] | None = None,
    org_calendar: bool = False,
) -> RawEvent:
    """A normalized structured event as the scanner's RawEvent (contacts stripped from text).

    A street address ships only when the host is an organization: the calendar is the
    organization's own site (`org_calendar`) or the organizer passed `organization_name`.
    Aggregator events by private hosts keep city, state and ZIP only (no home addresses).
    """
    org_hosted = org_calendar or bool(event.get("organizer"))
    street = event.get("street") if org_hosted else None
    venue = event.get("venue")
    if venue and not org_hosted and re.match(r"\d", venue):
        venue = None
    text_parts = [event.get("name"), event.get("description"), venue, street]
    place = ", ".join(x for x in (event.get("city"), event.get("state")) if x)
    if place:
        text_parts.append(place)
    meta = {
        "structured": True,
        "street": street,
        "state": event.get("state"),
        "postal": event.get("postal"),
        "event_status": event.get("status"),
        "start_raw": event.get("start_raw"),
    }
    if event.get("organizer_withheld"):
        meta["organizer_withheld"] = True
    meta.update(extra or {})
    return RawEvent(
        source=source,
        source_url=event.get("url") or fallback_url,
        title=event.get("name"),
        start=event.get("start"),
        end=event.get("end"),
        venue=venue,
        city=event.get("city") or city,
        region=region_of(event, region),
        text=strip_personal_contacts(" · ".join(str(x) for x in text_parts if x)[:1200]),
        status="cancelled" if event.get("status") == "cancelled" else None,
        host_org=event.get("organizer"),
        extra={k: v for k, v in meta.items() if v not in (None, "")},
    )
