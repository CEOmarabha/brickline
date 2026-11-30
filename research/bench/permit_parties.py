"""BricklineBench B-XFM-1: permit_parties build variants on a fixed set of permit CSV pages.

    python -m research.bench.permit_parties                       # data/raw/permits/page-*.csv
    python -m research.bench.permit_parties --glob '/path/page-*.csv' --date 2026-11-28

Each variant runs three times in a fresh subprocess (fresh DuckDB, fresh peak RSS). Every challenger must
return exactly the champion's rows (EXCEPT ALL in both directions is empty) or it fails. Results go to
research/findings/bench-permit-parties-<date>.json.
"""

from __future__ import annotations

import argparse
import json
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

import duckdb

from engine.db import RAW
from engine.warehouse import permit_parties_sql

FINDINGS = Path("research/findings")
COLUMNS = "permit_id, slot, role_raw, name_raw, role, name_key"


def _source(glob: str) -> str:
    return f"read_csv('{glob}', header=true, all_varchar=true, union_by_name=true)"


def _role_and_key() -> str:
    return permit_parties_sql("SRC").split("FROM (\n", 1)[0]


def _union_all(source: str) -> str:
    unions = " UNION ALL ".join(
        f"SELECT id AS permit_id, {i} AS slot, upper(trim(contact_{i}_type)) AS role_raw, "
        f"upper(trim(contact_{i}_name)) AS name_raw FROM {source} "
        f"WHERE contact_{i}_name IS NOT NULL AND trim(contact_{i}_name) <> ''"
        for i in range(1, 16)
    )
    return f"{_role_and_key()}FROM ({unions})"


def _unpivot(source: str) -> str:
    pairs = ", ".join(f'(contact_{i}_type, contact_{i}_name) AS "{i}"' for i in range(1, 16))
    inner = (
        "SELECT id AS permit_id, CAST(slot AS INTEGER) AS slot, upper(trim(t)) AS role_raw, upper(trim(n)) AS name_raw "
        f"FROM (UNPIVOT (SELECT * FROM {source}) ON {pairs} INTO NAME slot VALUE t, n) "
        "WHERE n IS NOT NULL AND trim(n) <> ''"
    )
    return f"{_role_and_key()}FROM ({inner})"


STAGE_COLS = "id, " + ", ".join(f"contact_{i}_type, contact_{i}_name" for i in range(1, 16))


def variants(glob: str) -> dict[str, list[str]]:
    src = _source(glob)
    return {
        "champion_list_index_single_scan": [f"CREATE TABLE pp AS {permit_parties_sql(src)}"],
        "old_union_all_15_scans": [f"CREATE TABLE pp AS {_union_all(src)}"],
        "stage_once_then_union_all": [
            f"CREATE TEMP TABLE raw AS SELECT {STAGE_COLS} FROM {src}",
            f"CREATE TABLE pp AS {_union_all('raw')}",
        ],
        "unpivot_single_scan": [f"CREATE TABLE pp AS {_unpivot(src)}"],
    }


def _child(glob: str, name: str, db_path: str) -> None:
    con = duckdb.connect(db_path)
    con.execute("SET preserve_insertion_order = false")
    started = time.perf_counter()
    for stmt in variants(glob)[name]:
        con.execute(stmt)
    seconds = time.perf_counter() - started
    rows = con.execute("SELECT count(*) FROM pp").fetchone()[0]
    con.close()
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    print(json.dumps({"seconds": seconds, "rows": rows, "max_rss_mb": rss}))


def _plan_scans(glob: str, name: str) -> int:
    con = duckdb.connect()
    stmts = variants(glob)[name]
    for stmt in stmts[:-1]:
        con.execute(stmt)
    select = stmts[-1].split(" AS ", 1)[1]
    plan = "\n".join(row[1] for row in con.execute(f"EXPLAIN ANALYZE {select}").fetchall())
    return plan.count("READ_CSV")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--glob", default=str(RAW / "permits" / "page-*.csv"))
    ap.add_argument("--date", default=date.today().isoformat())
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--child", nargs=2, metavar=("VARIANT", "DB"), help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.child:
        _child(args.glob, *args.child)
        return 0

    con = duckdb.connect()
    result = {
        "suite": "B-XFM-1 permit_parties",
        "date": args.date,
        "duckdb": duckdb.__version__,
        "input_glob": args.glob,
        "input_rows": con.execute(f"SELECT count(*) FROM {_source(args.glob)}").fetchone()[0],
        "variants": {},
    }
    with tempfile.TemporaryDirectory() as tmp:
        for name in variants(args.glob):
            runs = []
            for rep in range(args.repeats):
                db = str(Path(tmp) / f"{name}-{rep}.duckdb")
                out = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "research.bench.permit_parties",
                        "--glob",
                        args.glob,
                        "--child",
                        name,
                        db,
                    ],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                runs.append(json.loads(out.stdout.strip().splitlines()[-1]))
            result["variants"][name] = {
                "median_seconds": round(statistics.median(r["seconds"] for r in runs), 3),
                "all_seconds": [round(r["seconds"], 3) for r in runs],
                "rows": runs[0]["rows"],
                "peak_rss_mb": round(max(r["max_rss_mb"] for r in runs)),
                "read_csv_operators": _plan_scans(args.glob, name),
            }
            print(name, result["variants"][name], flush=True)
        check = duckdb.connect()
        check.execute(f"ATTACH '{Path(tmp) / 'champion_list_index_single_scan-0.duckdb'}' AS a (READ_ONLY)")
        for name in variants(args.glob):
            if name.startswith("champion"):
                continue
            check.execute(f"ATTACH '{Path(tmp) / f'{name}-0.duckdb'}' AS b (READ_ONLY)")
            a_minus_b = check.execute(
                f"SELECT count(*) FROM (SELECT {COLUMNS} FROM a.pp EXCEPT ALL SELECT {COLUMNS} FROM b.pp)"
            ).fetchone()[0]
            b_minus_a = check.execute(
                f"SELECT count(*) FROM (SELECT {COLUMNS} FROM b.pp EXCEPT ALL SELECT {COLUMNS} FROM a.pp)"
            ).fetchone()[0]
            result["variants"][name]["same_rows_as_champion"] = a_minus_b == 0 and b_minus_a == 0
            check.execute("DETACH b")
    FINDINGS.mkdir(parents=True, exist_ok=True)
    out_path = FINDINGS / f"bench-permit-parties-{args.date}.json"
    out_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out_path}")
    return 0 if all(v.get("same_rows_as_champion", True) for v in result["variants"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
