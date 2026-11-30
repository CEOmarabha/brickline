"""The single-pass permit_parties SQL returns exactly what the old 15-branch UNION ALL returned."""

from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

try:
    import duckdb

    from engine.warehouse import permit_parties_sql
except ImportError:  # engine.warehouse needs duckdb, which the scanner-only setup does not install
    duckdb = None


def union_all_sql(source: str) -> str:
    """The pre-2026-11-28 build: one SELECT per contact slot, joined with UNION ALL."""
    role_and_key = permit_parties_sql("SRC").split("FROM (\n", 1)[0]
    unions = " UNION ALL ".join(
        f"SELECT id AS permit_id, {i} AS slot, upper(trim(contact_{i}_type)) AS role_raw, "
        f"upper(trim(contact_{i}_name)) AS name_raw FROM {source} "
        f"WHERE contact_{i}_name IS NOT NULL AND trim(contact_{i}_name) <> ''"
        for i in range(1, 16)
    )
    return f"{role_and_key}FROM ({unions})"


@unittest.skipIf(duckdb is None, "duckdb not installed")
class PermitPartiesSqlTests(unittest.TestCase):
    def test_matches_union_all_rows_and_types(self):
        header = ["id"] + [f"contact_{i}_{f}" for i in range(1, 16) for f in ("type", "name")]
        rows = [
            {
                "id": "1",
                "contact_1_type": "CONTRACTOR-GENERAL CONTRACTOR",
                "contact_1_name": "Acme Builders, Inc.",
            },
            {
                "id": "2",
                "contact_1_type": "OWNER",
                "contact_1_name": "  ",
                "contact_3_type": "CONTRACTOR-ELECTRICAL",
                "contact_3_name": "Bright Electric LLC",
                "contact_15_type": "MASONRY CONTRACTOR",
                "contact_15_name": "The Brick Co",
            },
            {"id": "3"},
            {"id": "4", "contact_7_type": "", "contact_7_name": "Owner As General Contractor"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "page-0000.csv"
            with path.open("w", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=header)
                writer.writeheader()
                writer.writerows(rows)
            source = f"read_csv('{path}', header=true, all_varchar=true, union_by_name=true)"
            con = duckdb.connect()
            con.execute(f"CREATE TABLE old AS {union_all_sql(source)}")
            con.execute(f"CREATE TABLE new AS {permit_parties_sql(source)}")
            old = con.execute("SELECT * FROM old ORDER BY permit_id, slot").fetchall()
            new = con.execute("SELECT * FROM new ORDER BY permit_id, slot").fetchall()
            self.assertEqual(old, new)
            self.assertEqual(len(new), 4)
            old_types = con.execute("DESCRIBE old").fetchall()
            new_types = con.execute("DESCRIBE new").fetchall()
            self.assertEqual([(c[0], c[1]) for c in old_types], [(c[0], c[1]) for c in new_types])


if __name__ == "__main__":
    unittest.main()
