"""Results-as-a-service probe: how often does a public permit name the contractor who did the job?

    python research/probes/raas_verification_probe.py --since 2024-01-01

Reads the raw permit pages (data/raw/permits, `python -m engine.warehouse sync --only permits`), classifies each
permit with the warehouse's trade regexes and party roles, and reports per trade the share of permits that name
a contractor other than the owner. Where that share is high, a "won job" can be checked against public records
instead of the vendor's word (docs/29-results-as-a-service.md). Writes research/findings/raas-verification-<date>.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.classify.trades import PERMIT_TRADES, sql_flags  # noqa: E402
from engine.warehouse import _csv, permit_parties_sql  # noqa: E402

TRADES = (
    "porch",
    "masonry",
    "roofing",
    "electrical",
    "plumbing",
    "hvac",
    "signs",
    "elevator",
    "fire_alarm",
    "solar",
)
CONTRACTOR_ROLES = ("gc", "electrical", "plumbing", "hvac", "masonry", "sign", "elevator", "wrecking")
# The party role that would hold the trade's own contractor; porch, roofing, fire alarm and solar jobs are
# usually filed by the contractor as general contractor.
TRADE_ROLE = {
    "porch": "gc",
    "masonry": "masonry",
    "roofing": "gc",
    "electrical": "electrical",
    "plumbing": "plumbing",
    "hvac": "hvac",
    "signs": "sign",
    "elevator": "elevator",
    "fire_alarm": "gc",
    "solar": "gc",
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--since", default="2024-01-01", help="issue_date lower bound (inclusive)")
    ap.add_argument("--date", default=date.today().isoformat())
    args = ap.parse_args()

    con = duckdb.connect()
    con.execute("SET preserve_insertion_order = false")
    flags = sql_flags(
        "upper(coalesce(permit_type,'') || ' ' || coalesce(work_type,'') || ' ' || coalesce(work_description,''))",
        PERMIT_TRADES,
    )
    con.execute(f"""
        CREATE TABLE p AS
        SELECT id, try_cast(issue_date AS TIMESTAMP)::DATE AS issue_date, {flags}
        FROM {_csv("permits")}
    """)
    con.execute(f"CREATE TABLE pp AS {permit_parties_sql(_csv('permits'))}")
    roles = ", ".join(f"'{r}'" for r in CONTRACTOR_ROLES)
    con.execute(f"""
        CREATE TABLE named AS
        SELECT DISTINCT permit_id FROM pp
        WHERE role IN ({roles}) OR (role_raw LIKE '%CONTRACTOR%' AND role NOT IN ('owner', 'owner_gc'))
    """)
    rows = {}
    for trade in TRADES:
        col = f"t_{trade}"
        total, named, own_role = con.execute(
            f"""
            SELECT count(*), count(n.permit_id),
                count(*) FILTER (WHERE EXISTS (
                    SELECT 1 FROM pp WHERE pp.permit_id = p.id AND pp.role = '{TRADE_ROLE[trade]}'))
            FROM p LEFT JOIN named n ON n.permit_id = p.id
            WHERE p.{col} AND p.issue_date >= DATE '{args.since}'
            """
        ).fetchone()
        rows[trade] = {
            "permits": total,
            "name_a_contractor": named,
            "share": round(named / total, 3) if total else None,
            "trade_role": TRADE_ROLE[trade],
            "name_the_trade_role": own_role,
            "trade_role_share": round(own_role / total, 3) if total else None,
        }
        print(
            f"{trade:12} {total:7} permits  any contractor {rows[trade]['share']}  "
            f"{TRADE_ROLE[trade]} role {rows[trade]['trade_role_share']}"
        )
    out = {
        "probe": "raas-verification",
        "date": args.date,
        "issued_since": args.since,
        "definition": "permit names a party whose role is a contractor trade or whose role text contains CONTRACTOR, "
        "excluding owners and owner-as-general-contractor",
        "trades": rows,
    }
    path = Path("research/findings") / f"raas-verification-{args.date}.json"
    path.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
