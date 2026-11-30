"""Daily event-lead scanner.

    uv run python -m engine.leads.event_scan

Collects public calendars (Park District, DCASE, tourism RSS, CDOT when the warehouse
exists) plus configured social/listing providers, geo-fences to Chicagoland / Milwaukee /
NW Indiana, extracts/dedups/scores, and writes web/data/event-leads.json plus a 7 AM
America/Chicago digest. Optional Postgres upsert when DATABASE_URL is set.

    uv run python -m engine.leads.event_scan --public-only
    uv run python -m engine.leads.event_scan --no-llm

`--public-only` still runs listing collectors (Eventbrite city pages, Meetup, …) and skips
authenticated Facebook / Instagram / TikTok. GitHub Actions always uses --public-only.

The shipped list and digest hold only upcoming items seen in the last 7 days; the gitignored
data/event-scan-state.json keeps every item. `--check-digest-age` exits 1 when the newest
digest is older than 30 hours.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

from engine.collect.calendars import collect_seed_calendars
from engine.collect.event_feeds import (
    MCCORMICK_PLACE_NOTE,
    MILWAUKEE_PERMITS_NOTE,
    PARK_FRESHNESS_SOURCE,
    WINDOW_DAYS,
    check_park_district_freshness,
    collect_dcase_special_events,
    collect_park_district,
    collect_rss_calendars,
    collect_warehouse_cdot,
)
from engine.collect.http import request_stats, reset_request_stats
from engine.collect.social import collect_social
from engine.collect.social.config import load_dotenv_secrets
from engine.leads import event_extract, event_store
from engine.leads.event_models import chicago_now, chicago_today

METRICS_DIR = Path("data/metrics")
DIGEST_HOUR = 7


def collect_all(*, public_only: bool, timings: dict[str, float] | None = None) -> tuple[list, list[dict]]:
    notes: list[dict] = [MILWAUKEE_PERMITS_NOTE, MCCORMICK_PLACE_NOTE]
    items = []
    timings = {} if timings is None else timings
    # Seed calendars are other hosts entirely, so they run beside the serial collectors.
    pool = ThreadPoolExecutor(max_workers=1)
    calendars_future = pool.submit(_timed, collect_seed_calendars)
    for fn, label in (
        (collect_park_district, "chicago_park_district"),
        (collect_dcase_special_events, "chicago_dcase"),
        (collect_rss_calendars, "tourism_rss"),
        (collect_warehouse_cdot, "chicago_cdot"),
    ):
        started = time.monotonic()
        try:
            batch = fn()
            items.extend(batch)
            notes.append({"source": label, "status": "ok", "count": len(batch)})
        except Exception as exc:
            notes.append({"source": label, "status": "error", "detail": f"{type(exc).__name__}: {exc}"[:240]})
        timings[label] = round(time.monotonic() - started, 3)
    started = time.monotonic()
    try:
        notes.append(check_park_district_freshness())
    except Exception as exc:
        notes.append(
            {
                "source": PARK_FRESHNESS_SOURCE,
                "status": "error",
                "detail": f"{type(exc).__name__}: {exc}"[:240],
            }
        )
    timings["park_district_freshness"] = round(time.monotonic() - started, 3)
    started = time.monotonic()
    try:
        social, social_notes = collect_social(authenticated=not public_only)
        items.extend(social)
        notes.extend(social_notes)
        notes.append(
            {
                "source": "social",
                "status": "ok",
                "count": len(social),
                "authenticated": not public_only,
            }
        )
    except Exception as exc:
        notes.append({"source": "social", "status": "error", "detail": f"{type(exc).__name__}: {exc}"[:240]})
    timings["social_and_listings"] = round(time.monotonic() - started, 3)
    try:
        (calendar_items, calendar_notes), seconds = calendars_future.result()
        timings["public_calendars_overlapped"] = seconds
        items.extend(calendar_items)
        notes.extend(calendar_notes)
        notes.append({"source": "public_calendars", "status": "ok", "count": len(calendar_items)})
    except Exception as exc:
        notes.append(
            {"source": "public_calendars", "status": "error", "detail": f"{type(exc).__name__}: {exc}"[:240]}
        )
    finally:
        pool.shutdown(wait=True)
    return items, notes


def _timed(fn):
    started = time.monotonic()
    result = fn()
    return result, round(time.monotonic() - started, 3)


def build_rows(raw_items, *, use_llm: bool, stats: dict[str, int] | None = None) -> list[dict]:
    today = chicago_today()
    hi = today + timedelta(days=WINDOW_DAYS)
    stats = {} if stats is None else stats
    stats.update(raw=len(raw_items), outside_regions=0, outside_window=0)
    rows = []
    for item in raw_items:
        if not event_extract.in_fence(item):
            stats["outside_regions"] += 1
            continue
        if item.start:
            try:
                start = date.fromisoformat(item.start[:10])
                last = event_store.last_day(
                    {
                        "source": item.source,
                        "start": item.start,
                        "end": item.end,
                        "text": item.text,
                        "title": item.title,
                    }
                )
                if (last is not None and last < today - timedelta(days=1)) or start > hi:
                    stats["outside_window"] += 1
                    continue
            except ValueError:
                pass
        extracted = event_extract.enrich(item, use_llm=use_llm)
        row = item.to_dict()
        row.update(extracted)
        row["start"] = extracted.get("date") or item.start
        row["score"] = 0.0
        rows.append(row)
    for row in rows:
        row["score"] = event_extract.score(row, today)
    kept = event_extract.dedup(rows)
    stats.update(extracted=len(rows), duplicates_merged=len(rows) - len(kept), kept=len(kept))
    return kept


def reclassify_previous(previous: dict[str, dict], today: date) -> dict[str, dict]:
    """Stored rows not seen again would keep the classification of the run that found them."""
    out = {}
    for key, row in previous.items():
        row = event_extract.reclassify(row)
        row["score"] = event_extract.score(row, today)
        out[key] = row
    return out


def write_metrics(metrics: dict, *, as_of: str, directory: Path = METRICS_DIR) -> Path:
    """Run metrics for baselines (gitignored). Holds counts and timings only, never page text or secrets."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"event-scan-{as_of}.json"
    path.write_text(json.dumps(metrics, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def run(*, public_only: bool, use_llm: bool, require_chicago_hour: bool) -> int:
    load_dotenv_secrets()
    now = chicago_now()
    if require_chicago_hour:
        # GitHub starts scheduled runs late (7-9 hours late on 2026-11-26..28), so an exact-hour gate never
        # fired. Run once per Chicago day, on the first trigger at or after 07:00.
        if now.hour < DIGEST_HOUR:
            print(
                f"skip: local Chicago time is {now.isoformat()}, the digest runs from 07:00 America/Chicago"
            )
            return 0
        if event_store.digest_as_of() == now.date().isoformat():
            print(f"skip: the {now.date().isoformat()} America/Chicago digest already exists")
            return 0
    started = time.monotonic()
    reset_request_stats()
    event_extract.reset_llm_stats()
    timings: dict[str, float] = {}
    raw, notes = collect_all(public_only=public_only, timings=timings)
    previous = reclassify_previous(event_store.load_previous(), now.date())
    pipeline: dict[str, int] = {}
    t0 = time.monotonic()
    rows = build_rows(raw, use_llm=use_llm, stats=pipeline)
    timings["extract_score_dedup"] = round(time.monotonic() - t0, 3)
    t0 = time.monotonic()
    merged = event_store.merge(previous, rows, now)
    pg = event_store.upsert_postgres(merged)
    merged = event_store.apply_postgres_reviews(merged)
    merged = event_store.apply_local_reviews(merged)
    as_of = now.date().isoformat()
    event_store.write_json(merged, notes=notes, as_of=as_of, now=now)
    event_store.write_digest(merged, as_of=as_of, now=now)
    shipped, dropped = event_store.split_active(merged, now)
    timings["merge_and_write"] = round(time.monotonic() - t0, 3)
    by = {}
    for r in merged:
        by[r.get("source") or "?"] = by.get(r.get("source") or "?", 0) + 1
    hosts = request_stats()
    totals = {k: sum(h[k] for h in hosts.values()) for k in ("requests", "ok", "retries", "failed", "bytes")}
    metrics_path = write_metrics(
        {
            "as_of": as_of,
            "started_at": now.isoformat(),
            "wall_seconds": round(time.monotonic() - started, 3),
            "public_only": public_only,
            "use_llm": use_llm,
            "timings_seconds": timings,
            "pipeline": pipeline,
            "stored": {
                "total": len(merged),
                "previous": len(previous),
                "new": sum(1 for r in merged if r.get("is_new")),
                "changed": sum(1 for r in merged if r.get("changed")),
                "by_source": by,
                "shipped": len(shipped),
                "dropped": dropped,
            },
            "source_freshness": [n for n in notes if n.get("source") == PARK_FRESHNESS_SOURCE],
            "http_totals": totals,
            "http_by_host": hosts,
            "llm": event_extract.llm_stats(),
        },
        as_of=as_of,
    )
    print(
        f"event-scan {as_of} America/Chicago: {len(raw)} raw -> {len(merged)} stored "
        f"(new {sum(1 for r in merged if r.get('is_new'))}); postgres {pg}; by source {by}"
    )
    print(
        f"  shipped {len(shipped)}; held back in history: {dropped['past']} past, "
        f"{dropped['unseen']} unseen for over {event_store.UNSEEN_DAYS} days"
    )
    print(
        f"  http: {totals['requests']} requests, {totals['retries']} retries, {totals['failed']} failed, "
        f"{totals['bytes'] / 1e6:.1f} MB; metrics {metrics_path}"
    )
    for n in notes:
        if n.get("status") not in {"ok"}:
            print(
                f"  {n.get('source')}: {n.get('status')} {n.get('detail') or n.get('records_path') or n.get('note') or ''}"[
                    :220
                ]
            )
    return 0


def check_digest_age(*, max_hours: float = event_store.DIGEST_MAX_AGE_HOURS) -> int:
    """Exit 1 when the newest digest is missing or older than max_hours, so a silent outage turns CI red."""
    now = chicago_now()
    age = event_store.digest_age_hours(now)
    if age is None:
        print(f"stale: no readable digest at {event_store.DIGEST_OUT}")
        return 1
    generated = event_store.digest_generated_at()
    label = generated.astimezone(now.tzinfo).isoformat() if generated else "unknown"
    if age > max_hours:
        print(f"stale: the newest digest is {age:.1f} h old (written {label}), limit {max_hours:g} h")
        return 1
    print(f"fresh: the newest digest is {age:.1f} h old (written {label}), limit {max_hours:g} h")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--public-only",
        action="store_true",
        help="skip authenticated Facebook/Instagram/TikTok; still run public listings",
    )
    ap.add_argument("--no-llm", action="store_true", help="rule-based extract only")
    ap.add_argument(
        "--require-chicago-hour",
        action="store_true",
        help="once per America/Chicago day: no-op before 07:00 or when today's digest already exists",
    )
    ap.add_argument(
        "--check-digest-age",
        action="store_true",
        help=f"no scan: exit 1 when the newest digest is older than {event_store.DIGEST_MAX_AGE_HOURS} hours",
    )
    args = ap.parse_args()
    if args.check_digest_age:
        return check_digest_age()
    use_llm = not args.no_llm and event_extract.llm_available()
    return run(public_only=args.public_only, use_llm=use_llm, require_chicago_hour=args.require_chicago_hour)


if __name__ == "__main__":
    sys.exit(main())
