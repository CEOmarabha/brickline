"""BricklineBench B-APP-1: cold and warm request times for the main routes of a running `next start` server.

    cd web && env -u DATABASE_URL BRICKLINE_ALLOW_SIMULATED_VIEWER=1 npx next start -p 4318   # fresh process
    python -m research.bench.route_latency --base http://127.0.0.1:4318

The first request to each route is "cold" only for the first route (process start, PGlite migrations,
snapshot parse); later first requests are route-cold, process-warm. Restart the server between runs.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
import urllib.request

ROUTES = (
    "/",
    "/leads",
    "/events",
    "/events?tab=scanner",
    "/event-board",
    "/prospects",
    "/deals",
    "/opportunities",
    "/commercial",
)


def fetch(base: str, path: str) -> tuple[int, float, int]:
    started = time.perf_counter()
    with urllib.request.urlopen(base + path, timeout=60) as resp:
        body = resp.read()
        status = resp.status
    return status, (time.perf_counter() - started) * 1000, len(body)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base", default="http://127.0.0.1:4318")
    ap.add_argument("--warm", type=int, default=5)
    args = ap.parse_args()
    rows = []
    for route in ROUTES:
        status, first_ms, size = fetch(args.base, route)
        warm = [fetch(args.base, route)[1] for _ in range(args.warm)]
        rows.append(
            {
                "route": route,
                "status": status,
                "first_ms": round(first_ms),
                "warm_median_ms": round(statistics.median(warm)),
                "warm_max_ms": round(max(warm)),
                "html_kb": round(size / 1000),
            }
        )
    print(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
