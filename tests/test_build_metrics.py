"""X8: warehouse build metrics, step fingerprints, and skipping steps whose inputs did not change."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import duckdb

    from engine import pipeline, warehouse
    from engine.collect import socrata
except ImportError:  # engine.warehouse needs duckdb, which the scanner-only setup does not install
    duckdb = None

MARKER = "ZZ-PRIVATE-NAME"


def write_page(path: Path, rows: list[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("id,name\n" + "".join(f"{i},{n}\n" for i, n in rows), encoding="utf-8")


def fixture_steps() -> list:
    return [
        warehouse.BuildStep(
            "alpha",
            (
                "CREATE TABLE alpha AS SELECT id, upper(name) AS name "
                "FROM read_csv('data/raw/alpha/page-*.csv', header=true, all_varchar=true)",
            ),
        ),
        warehouse.BuildStep(
            "beta",
            (
                "CREATE TABLE beta AS SELECT id, name FROM read_csv('data/raw/beta/page-*.csv', header=true, "
                "all_varchar=true)",
                "UPDATE beta SET name = lower(name)",
            ),
        ),
    ]


def table_rows(table: str) -> list[tuple]:
    con = duckdb.connect(str(warehouse.DB_PATH), read_only=True)
    try:
        return con.execute(f"SELECT * FROM {table} ORDER BY ALL").fetchall()
    finally:
        con.close()


@unittest.skipIf(duckdb is None, "duckdb not installed")
class WarehouseBuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cwd = os.getcwd()
        os.chdir(self.tmp.name)
        write_page(Path("data/raw/alpha/page-0000.csv"), [("1", "anna"), ("2", MARKER)])
        write_page(Path("data/raw/beta/page-0000.csv"), [("1", "X"), ("2", "Y")])
        self.quiet = mock.patch("builtins.print")
        self.quiet.start()

    def tearDown(self):
        self.quiet.stop()
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def build(self, steps=None, force=False) -> dict:
        path = warehouse.run_build(steps or fixture_steps(), force=force)
        return json.loads(path.read_text())

    def test_first_build_records_timings_rows_and_sizes(self):
        m = self.build()
        self.assertEqual(m["status"], "full")
        self.assertEqual(m["steps"]["alpha"]["status"], "built")
        self.assertEqual(m["steps"]["alpha"]["rows"], 2)
        self.assertEqual(m["steps"]["beta"]["input_files"], 1)
        self.assertGreater(m["steps"]["beta"]["input_bytes"], 0)
        self.assertGreaterEqual(m["steps"]["alpha"]["seconds"], 0)
        self.assertGreater(m["warehouse_bytes"], 0)
        self.assertEqual(table_rows("beta"), [("1", "x"), ("2", "y")])

    def test_no_change_rerun_leaves_the_warehouse_untouched(self):
        self.build()
        before = warehouse.DB_PATH.stat().st_mtime_ns
        m = self.build()
        self.assertEqual(m["status"], "unchanged")
        self.assertEqual(m["counts"], {"built": 0, "reused": 0, "unchanged": 2})
        self.assertEqual(m["steps"]["alpha"]["rows"], 2)
        self.assertEqual(warehouse.DB_PATH.stat().st_mtime_ns, before)

    def test_identical_redownload_is_unchanged(self):
        self.build()
        page = Path("data/raw/alpha/page-0000.csv")
        content = page.read_bytes()
        page.unlink()
        page.write_bytes(content)
        os.utime(page, ns=(1, 1))
        self.assertEqual(self.build()["status"], "unchanged")

    def test_changed_page_rebuilds_only_that_table_and_matches_a_full_build(self):
        self.build()
        write_page(Path("data/raw/beta/page-0000.csv"), [("1", "X"), ("2", "Y"), ("3", "Z")])
        m = self.build()
        self.assertEqual(m["status"], "partial")
        self.assertEqual(m["steps"]["alpha"]["status"], "reused")
        self.assertEqual(m["steps"]["beta"]["status"], "built")
        partial = {t: table_rows(t) for t in ("alpha", "beta")}
        forced = self.build(force=True)
        self.assertEqual(forced["status"], "forced")
        self.assertEqual(forced["counts"]["built"], 2)
        self.assertEqual({t: table_rows(t) for t in ("alpha", "beta")}, partial)

    def test_new_page_and_changed_sql_rebuild_the_step(self):
        self.build()
        write_page(Path("data/raw/alpha/page-0001.csv"), [("3", "carl")])
        self.assertEqual(self.build()["steps"]["alpha"]["status"], "built")
        steps = fixture_steps()
        steps[1] = warehouse.BuildStep("beta", (steps[1].sql[0],))
        m = self.build(steps)
        self.assertEqual((m["steps"]["alpha"]["status"], m["steps"]["beta"]["status"]), ("reused", "built"))
        self.assertEqual(table_rows("beta"), [("1", "X"), ("2", "Y")])

    def test_partial_build_drops_tables_of_removed_steps(self):
        self.build()
        m = self.build(
            fixture_steps()[:1] + [warehouse.BuildStep("gamma", ("CREATE TABLE gamma AS SELECT 1 AS x",))]
        )
        self.assertEqual((m["steps"]["alpha"]["status"], m["steps"]["gamma"]["status"]), ("reused", "built"))
        con = duckdb.connect(str(warehouse.DB_PATH), read_only=True)
        try:
            tables = sorted(r[0] for r in con.execute("SELECT table_name FROM duckdb_tables()").fetchall())
        finally:
            con.close()
        self.assertEqual(tables, ["alpha", "gamma"])
        self.assertEqual(table_rows("alpha"), [("1", "ANNA"), ("2", MARKER.upper())])

    def test_failed_sync_still_writes_metrics(self):
        with (
            mock.patch.object(warehouse.noaa, "sync", side_effect=RuntimeError("HTTP 503")),
            mock.patch.object(warehouse.swdi, "sync") as later,
            self.assertRaises(RuntimeError),
        ):
            warehouse.sync(["noaa", "swdi"])
        later.assert_not_called()
        (path,) = Path("data/metrics").glob("warehouse-sync-*.json")
        m = json.loads(path.read_text())
        self.assertEqual(m["failed_source"], "noaa")
        self.assertEqual(m["sources"]["noaa"]["error"], "RuntimeError")
        self.assertNotIn("swdi", m["sources"])

    def test_replaced_warehouse_file_is_not_trusted(self):
        self.build()
        warehouse.DB_PATH.unlink()
        m = self.build()
        self.assertEqual(m["status"], "full")
        self.assertEqual(m["counts"]["reused"], 0)

    def test_metrics_and_manifest_hold_no_record_values(self):
        self.build()
        write_page(Path("data/raw/beta/page-0000.csv"), [("1", "W")])
        self.build()
        files = [pipeline.MANIFEST, *pipeline.METRICS_DIR.iterdir()]
        for f in files:
            text = f.read_text()
            self.assertNotIn(MARKER, text, f)
            self.assertNotIn("anna", text, f)

    def test_step_inputs_come_from_the_sql(self):
        steps = {s.table: s for s in warehouse.build_steps(Path("data/raw/clerk/zoning_changes.jsonl"))}
        self.assertEqual(steps["permit_parties"].inputs(), ["data/raw/permits/page-*.csv"])
        self.assertEqual(
            steps["tracts"].inputs(), ["data/raw/tracts_2010/page-*.csv", "data/raw/tracts_2020/page-*.csv"]
        )
        self.assertIn("zoning_changes", steps)
        self.assertNotIn("zoning_changes", {s.table for s in warehouse.build_steps()})
        for step in steps.values():
            self.assertTrue(step.inputs(), step.table)
            self.assertTrue(step.sql[0].lstrip().startswith(f"CREATE TABLE {step.table} AS"), step.table)


@unittest.skipIf(duckdb is None, "duckdb not installed")
class AppDataStepTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cwd = os.getcwd()
        os.chdir(self.tmp.name)
        Path("data").mkdir()
        Path("web/data").mkdir(parents=True)
        warehouse.DB_PATH.write_bytes(b"warehouse v1")
        Path("web/data/in.json").write_text("{}")
        self.step = pipeline.Step("demo", "engine.leads.lifecycles", inputs=("web/data/in.json",))
        self.manifest = {"version": pipeline.MANIFEST_VERSION}
        self.calls = 0

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def runner(self, step):
        self.calls += 1
        Path("web/data/demo.json").write_text('{"n": 1}')
        return 0

    def run_step(self, force=False):
        hashes = pipeline.FileHashes(self.manifest.get("file_hashes"))
        result = pipeline.run_step(self.step, self.manifest, hashes, force=force, runner=self.runner)
        self.manifest["file_hashes"] = hashes.to_manifest()
        return result

    def test_skips_until_an_input_or_output_changes(self):
        first = self.run_step()
        self.assertEqual(first.status, "ran")
        self.assertEqual(first.outputs, {"web/data/demo.json": 8})
        self.assertEqual(self.run_step().status, "skipped")
        self.assertEqual(self.calls, 1)
        Path("web/data/in.json").write_text('{"changed": true}')
        self.assertEqual(self.run_step().status, "ran")
        self.assertEqual(self.run_step().status, "skipped")
        Path("web/data/demo.json").write_text("edited by hand")
        self.assertEqual(self.run_step().status, "ran")
        self.assertEqual(self.run_step(force=True).status, "ran")
        self.assertEqual(self.calls, 4)

    def test_warehouse_change_reruns(self):
        self.run_step()
        warehouse.DB_PATH.write_bytes(b"warehouse v2, rebuilt")
        self.assertEqual(self.run_step().status, "ran")

    def test_failed_run_is_not_recorded(self):
        self.run_step()
        Path("web/data/in.json").write_text("[]")
        result = pipeline.run_step(self.step, self.manifest, pipeline.FileHashes(), runner=lambda s: 3)
        self.assertEqual((result.status, result.returncode), ("failed", 3))
        self.assertNotIn("demo", self.manifest["steps"])

    def test_engine_sources_follow_imports(self):
        names = {
            p.relative_to(pipeline.ENGINE).as_posix()
            for p in pipeline.engine_sources("engine.leads.lifecycles")
        }
        self.assertTrue({"leads/lifecycles.py", "db.py", "score/signals.py", "__init__.py"} <= names)
        self.assertNotIn("leads/snapshot.py", names)

    def test_declared_steps(self):
        self.assertEqual(set(pipeline.STEPS), {"snapshot", "events", "lifecycles"})
        self.assertIn("web/data/snapshot.json", pipeline.STEPS["lifecycles"].inputs)


@unittest.skipIf(duckdb is None, "duckdb not installed")
class SocrataPageLogTests(unittest.TestCase):
    def test_logs_downloaded_pages_only(self):
        pages = [b"id\n" + b"".join(b"%d\n" % i for i in range(2)), b"id\n9\n"]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(socrata, "get_bytes", side_effect=pages):
            out = Path(tmp)
            log: list[dict] = []
            socrata.export_csv(
                "example.org", "abcd-1234", "id", None, out, page_size=2, log=lambda m: None, page_log=log
            )
            self.assertEqual(
                [(p["page"], p["offset"], p["rows"], p["bytes"]) for p in log],
                [("page-0000.csv", 0, 2, 7), ("page-0001.csv", 2, 1, 5)],
            )
            again: list[dict] = []
            socrata.export_csv(
                "example.org", "abcd-1234", "id", None, out, page_size=2, log=lambda m: None, page_log=again
            )
            self.assertEqual(again, [])


if __name__ == "__main__":
    unittest.main()
