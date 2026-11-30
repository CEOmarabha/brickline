"""Request, LLM and pipeline counters used for the engineering baseline (docs/22)."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import urllib.error
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from engine.collect import http
from engine.leads import event_extract, event_scan
from engine.leads.event_models import RawEvent, chicago_today


class _Resp:
    def __init__(self, body: bytes):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class RequestStatsTests(unittest.TestCase):
    def setUp(self):
        http.reset_request_stats()

    def test_retry_then_success_is_counted_per_host(self):
        attempts = [
            urllib.error.HTTPError("https://ex.test/a", 503, "busy", {}, io.BytesIO(b"")),
            _Resp(b"hello"),
        ]

        def fake_urlopen(req, timeout):
            item = attempts.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            body = http.get_bytes("https://ex.test/a", sleep=lambda s: None)
        self.assertEqual(body, b"hello")
        stats = http.request_stats()["ex.test"]
        self.assertEqual(stats["requests"], 2)
        self.assertEqual(stats["retries"], 1)
        self.assertEqual(stats["ok"], 1)
        self.assertEqual(stats["failed"], 0)
        self.assertEqual(stats["bytes"], 5)

    def test_final_failure_is_not_a_retry(self):
        def fake_urlopen(req, timeout):
            raise urllib.error.HTTPError("https://ex.test/b", 404, "gone", {}, io.BytesIO(b""))

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            with self.assertRaises(http.FetchError):
                http.get_bytes("https://ex.test/b", sleep=lambda s: None)
        stats = http.request_stats()["ex.test"]
        self.assertEqual((stats["requests"], stats["retries"], stats["failed"]), (1, 0, 1))


class LlmStatsTests(unittest.TestCase):
    def test_openai_compatible_usage_is_recorded(self):
        event_extract.reset_llm_stats()
        body = {
            "choices": [{"message": {"content": json.dumps({"event_name": "Fest", "confidence": 0.8})}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 30},
        }
        item = RawEvent(source="rss", source_url="https://ex.test/e", title="Fest", text="Fest in Chicago")
        env = {"OPENAI_BASE_URL": "http://localhost:11434/v1", "OPENAI_MODEL": "llama3.2"}
        with patch.dict(os.environ, env, clear=False):
            os.environ.pop("ANTHROPIC_API_KEY", None)
            with patch("urllib.request.urlopen", return_value=_Resp(json.dumps(body).encode())):
                self.assertIsNotNone(event_extract.llm_extract(item))
        stats = event_extract.llm_stats()["localhost:11434 llama3.2"]
        self.assertEqual(stats["requests"], 1)
        self.assertEqual(stats["parsed"], 1)
        self.assertEqual(stats["input_tokens"], 120)
        self.assertEqual(stats["output_tokens"], 30)


class PipelineStatsTests(unittest.TestCase):
    def test_build_rows_counts_each_drop(self):
        today = chicago_today()
        soon = (today + timedelta(days=20)).isoformat()
        far = (today + timedelta(days=400)).isoformat()
        items = [
            RawEvent(
                source="rss",
                source_url="https://ex.test/1",
                title="Fest",
                start=soon,
                city="Chicago",
                region="chicagoland",
            ),
            RawEvent(
                source="rss",
                source_url="https://ex.test/2",
                title="Fest",
                start=soon,
                city="Chicago",
                region="chicagoland",
            ),
            RawEvent(
                source="rss",
                source_url="https://ex.test/3",
                title="Late Fest",
                start=far,
                city="Chicago",
                region="chicagoland",
            ),
            RawEvent(
                source="facebook",
                source_url="https://ex.test/4",
                title="Austin TX party",
                text="Austin Texas",
            ),
        ]
        stats: dict[str, int] = {}
        kept = event_scan.build_rows(items, use_llm=False, stats=stats)
        self.assertEqual(stats["raw"], 4)
        self.assertEqual(stats["outside_regions"], 1)
        self.assertEqual(stats["outside_window"], 1)
        self.assertEqual(stats["extracted"], 2)
        self.assertEqual(stats["duplicates_merged"], 1)
        self.assertEqual(stats["kept"], len(kept))

    def test_write_metrics_is_counts_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = event_scan.write_metrics({"pipeline": {"raw": 3}}, as_of="2026-11-28", directory=Path(tmp))
            self.assertEqual(path.name, "event-scan-2026-11-28.json")
            self.assertEqual(json.loads(path.read_text())["pipeline"]["raw"], 3)


if __name__ == "__main__":
    unittest.main()
