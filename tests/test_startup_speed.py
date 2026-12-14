"""What keeps the app quick to open on a phone and on the Mac.

Each pin here guards one cause of a slow launch that was measured and removed:
the plan rebuild that ran before the server could listen, the uncompressed
370 KB page sent on every open, the third-party map script that blocked the
first paint, and the Today screen that waited for every Garmin answer before
drawing anything.
"""
from __future__ import annotations

import pathlib
import re
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = (ROOT / "static" / "index.html").read_text()


class ServerStartTests(unittest.TestCase):
    def test_importing_main_does_not_rebuild_the_plan(self) -> None:
        code = (
            "calls = []\n"
            "import app.plan as p\n"
            "p.seed = lambda *a, **k: calls.append('seed') or {}\n"
            "p.reconcile_seeded_plan = lambda *a, **k: calls.append('rec') or {}\n"
            "import app.main\n"
            "print('CALLS', len(calls))\n"
        )
        result = subprocess.run([sys.executable, "-c", code], capture_output=True,
                                text=True, timeout=120, cwd=ROOT)
        self.assertIn("CALLS 0", result.stdout,
                      f"stdout={result.stdout} stderr={result.stderr[-400:]}")

    def test_the_startup_thread_still_rebuilds_the_plan_before_the_calendar(self) -> None:
        source = (ROOT / "app" / "main.py").read_text()
        start = source.index("def _startup_sync")
        body = source[start:source.index("@app.get", start)]
        self.assertLess(body.index("_bootstrap_plan()"), body.index("calendar_sync.reconcile()"))
        self.assertIn("threading.Thread", body)


class PageDeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from fastapi.testclient import TestClient
        from app import main
        cls.client = TestClient(main.app)

    def test_the_page_is_compressed(self) -> None:
        r = self.client.get("/", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("content-encoding"), "gzip")

    def test_the_page_revalidates_and_answers_304_when_unchanged(self) -> None:
        r = self.client.get("/")
        cache = r.headers["cache-control"]
        self.assertIn("no-cache", cache)
        self.assertNotIn("no-store", cache)
        etag = r.headers["etag"]
        again = self.client.get("/", headers={"If-None-Match": etag})
        self.assertEqual(again.status_code, 304)
        self.assertEqual(again.content, b"")
        weak = self.client.get("/", headers={"If-None-Match": "W/" + etag})
        self.assertEqual(weak.status_code, 304)
        other = self.client.get("/", headers={"If-None-Match": '"something-else"'})
        self.assertEqual(other.status_code, 200)

    def test_the_coach_stream_is_never_gzipped(self) -> None:
        # A compressed NDJSON stream reaches the page in buffered lumps, not lines.
        from app import main
        gz = [m for m in main.app.user_middleware if m.cls.__name__ == "GZipMiddleware"]
        self.assertEqual(len(gz), 1)
        self.assertIn("application/x-ndjson", gz[0].kwargs["exclude_content_types"])
        self.assertIn("text/event-stream", gz[0].kwargs["exclude_content_types"])


class PageBootTests(unittest.TestCase):
    def test_no_blocking_third_party_script_in_the_head(self) -> None:
        head = PAGE[:PAGE.index("</head>")]
        for tag in re.findall(r"<script[^>]*\bsrc=[^>]*>", head):
            self.assertRegex(tag, r"\b(async|defer)\b", tag)
        self.assertNotIn("leaflet.css", head)

    def test_the_map_library_loads_on_demand(self) -> None:
        self.assertIn("function loadLeaflet()", PAGE)
        body = PAGE[PAGE.index("async function openActivity("):]
        self.assertLess(body.index("await loadLeaflet()"), body.index("L.map("))

    def test_today_draws_each_card_as_its_answer_arrives(self) -> None:
        body = PAGE[PAGE.index("async function loadDashboard()"):]
        body = body[:body.index("\n}\n")]
        # No single gate over the six core requests before the first render.
        self.assertNotRegex(body, r"const \[race, rd, sug, load, planResp, health\]\s*=\s*await")
        self.assertIn("paintDashSnap()", body)
        self.assertIn("pSug.then(", body)

    def test_the_saved_today_is_only_used_on_the_same_day(self) -> None:
        body = PAGE[PAGE.index("function paintDashSnap()"):]
        body = body[:body.index("\n}\n")]
        self.assertIn("s.day!==localToday()", body)


class FlyConfigTests(unittest.TestCase):
    def test_idle_machines_suspend_rather_than_stop(self) -> None:
        fly = (ROOT / "fly.toml").read_text()
        self.assertRegex(fly, r"auto_stop_machines\s*=\s*'suspend'")
        self.assertRegex(fly, r"auto_start_machines\s*=\s*true")


if __name__ == "__main__":
    unittest.main()
