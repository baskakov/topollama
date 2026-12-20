import unittest
from unittest.mock import patch

import topollama_metrics as metrics
from topollama import DataTable, Monitor, models


class MetricsTest(unittest.TestCase):
    def test_journal(self):
        lines = """
[GIN] 2026/12/20 - 23:10:33 | 200 | 34.2µs | localhost | POST "/v1/embeddings"
[GIN] 2026/12/20 - 23:10:32 | 503 | 1m2.5s | localhost | POST "/api/chat?foo=1"
[GIN] 2026/12/20 - 23:10:30 | 200 | 14ms | localhost | GET "/api/ps"
"""
        with patch.object(metrics, "command", return_value=lines):
            rows = metrics.requests()
        self.assertEqual(len(rows), 2)
        self.assertAlmostEqual(rows[0][-1], 0.0342)
        self.assertEqual(rows[1], ("23:10:32", "/api/chat", 503, 62500))

    def test_memory(self):
        _, rows = models(
            [{"name": "test", "size": 2**31, "size_vram": 2**30}, {}], False
        )
        self.assertEqual(rows[0][3], "50% GPU")
        self.assertEqual(rows[1][3], "—")

    def test_host(self):
        self.assertEqual(metrics.server("localhost"), "http://localhost:11434")
        self.assertEqual(metrics.server("https://example.org/"), "https://example.org")


class InterfaceTest(unittest.IsolatedAsyncioTestCase):
    async def test_switch(self):
        def fake(host, endpoint):
            return "1" if endpoint == "version" else [{"name": endpoint}]

        with patch.object(metrics, "fetch", fake):
            app = Monitor("http://example.org", 1)
            async with app.run_test(size=(80, 24)) as pilot:
                await pilot.pause(0.15)
                table = app.query_one(DataTable)
                self.assertEqual(table.get_row_at(0)[0].plain, "ps")
                await pilot.press("m")
                await pilot.pause(0.15)
                self.assertEqual(table.get_row_at(0)[0].plain, "tags")
                await pilot.press("space")
                self.assertTrue(app.paused)
                await pilot.resize_terminal(120, 40)
                self.assertFalse(app.query_one("#log").display)
