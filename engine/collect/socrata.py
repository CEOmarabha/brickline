"""Bulk export from Socrata (Tyler Data & Insights) open-data portals to local CSV pages."""

from __future__ import annotations

import csv
import time
import urllib.parse
from pathlib import Path

from engine.collect.http import get_bytes

csv.field_size_limit(2**24)


def export_csv(
    domain: str,
    dataset: str,
    select: str,
    where: str | None,
    out_dir: Path,
    page_size: int = 200_000,
    log=print,
    prefix: str = "page-",
    page_log: list[dict] | None = None,
) -> list[Path]:
    """Download every row matching `where` as CSV pages ordered by the internal row id.

    Pages are written atomically, so an interrupted run can resume where it stopped. Each page downloaded (not
    each cached one) appends {page, offset, rows, bytes, seconds} to `page_log` when given.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    pages: list[Path] = []
    offset = 0
    while True:
        path = out_dir / f"{prefix}{offset // page_size:04d}.csv"
        if not path.exists():
            params = {"$select": select, "$order": ":id", "$limit": str(page_size), "$offset": str(offset)}
            if where:
                params["$where"] = where
            url = f"https://{domain}/resource/{dataset}.csv?{urllib.parse.urlencode(params)}"
            t0 = time.monotonic()
            body = get_bytes(url)
            seconds = time.monotonic() - t0
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(body)
            tmp.rename(path)
            log(f"  {dataset}: page {offset // page_size} ({len(body) / 1e6:.1f} MB, {seconds:.1f} s)")
            fetched = {"page": path.name, "offset": offset, "bytes": len(body), "seconds": round(seconds, 3)}
        else:
            fetched = None
        pages.append(path)
        rows = count_rows(path)
        if fetched is not None and page_log is not None:
            page_log.append(fetched | {"rows": rows})
        if rows < page_size:
            return pages
        offset += page_size


def count_rows(path: Path) -> int:
    """Data rows of a CSV page. Counted as records, not lines: quoted fields can hold line breaks."""
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        return max(0, sum(1 for _ in csv.reader(fh)) - 1)
