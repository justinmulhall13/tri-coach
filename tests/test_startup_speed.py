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
        self.assertLess(body.index("_bootstrap_plan()"), body.index("_bg_sync()"))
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
        self.assertIn("/api/coach/chat/stream", main.UNCOMPRESSED_PATHS)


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

    def _body(self, head: str) -> str:
        body = PAGE[PAGE.index(head):]
        return body[:body.index("\n}\n")]

    def test_today_draws_each_card_as_its_answer_arrives(self) -> None:
        # The fallback for a server without /api/boot: one request per card,
        # with no single gate over the six core requests before the first render.
        body = self._body("async function loadDashboardEach(")
        self.assertNotRegex(body, r"const \[race, rd, sug, load, planResp, health\]\s*=\s*await")
        self.assertIn("pSug.then(", body)

    def test_today_opens_from_one_boot_request_then_swaps_in_fresh(self) -> None:
        body = self._body("async function loadDashboard(")
        self.assertIn("paintDashSnap()", body)
        # The first answer is the stored bundle and never waits on Garmin.
        self.assertLess(body.index('"/api/boot"'), body.index('"/api/boot?wait=1"'))
        self.assertIn("drawBoot(b, !b.stale, keep)", body)
        self.assertIn("loadDashboardEach(keep)", body)
        # The Refresh button asks for a real refresh, not the stored copy.
        self.assertIn('$("refresh").onclick=()=>loadDashboard({fresh:true});', PAGE)

    def test_the_rings_never_stay_as_empty_cards(self) -> None:
        # On the first open of a day the stored bundle withholds sleep and
        # recovery, and one 25 s wait can run out before Garmin answers. The
        # cards used to stay blank until the next focus.
        body = self._body("async function loadDashboard(")
        self.assertIn("showRingsWaiting()", body)
        self.assertIn("!f.stale||!f.refreshing", body)
        self.assertIn('j("/api/rings")', body)
        self.assertIn("showRingsWaiting(true)", body)
        self.assertIn("function showRingsWaiting(failed)", PAGE)

    def test_a_stored_answer_does_not_draw_errors_over_good_cards(self) -> None:
        body = self._body("function drawBoot(")
        self.assertIn("const use=v=>v!=null&&(final||!v.error);", body)

    def test_the_race_card_reads_the_block_start_from_the_plan_summary(self) -> None:
        # /api/boot sends a window of the plan, which starts last week, not on
        # the block's first day.
        body = self._body("function renderRaceCard(")
        self.assertIn("planResp.first_date", body)

    def test_the_saved_today_is_only_used_on_the_same_day(self) -> None:
        body = PAGE[PAGE.index("function paintDashSnap()"):]
        body = body[:body.index("\n}\n")]
        self.assertIn("s.day!==localToday()", body)


class ShellCacheTests(unittest.TestCase):
    SW = (ROOT / "static" / "sw.js").read_text()

    def test_the_worker_is_registered_on_every_device(self) -> None:
        # Not only where push exists: the Mac app and older phones open fast too.
        tail = PAGE[PAGE.index("const _bootAt=Date.now()"):PAGE.index("initPush();\nsetupCoachVoice();")]
        self.assertIn('navigator.serviceWorker.register("/sw.js")', tail)
        self.assertNotIn("PushManager", tail)

    def test_only_the_shell_is_served_from_the_cache(self) -> None:
        self.assertIn('req.mode !== "navigate"', self.SW)
        self.assertIn('url.pathname === "/"', self.SW)
        self.assertNotIn("/api/", self.SW.split("self.addEventListener(\"push\"")[0]
                         .replace("every /api/ request still goes to the server", ""))

    def test_the_cached_shell_is_answered_first_and_refreshed_behind_it(self) -> None:
        handler = self.SW[self.SW.index('self.addEventListener("fetch"'):]
        handler = handler[:handler.index("\n});\n")]
        self.assertLess(handler.index("refreshShell(cache, cached)"), handler.index("return cached;"))
        self.assertIn("event.waitUntil(fresh", handler)

    def test_a_proxy_error_page_is_never_kept(self) -> None:
        body = self.SW[self.SW.index("function isGoodShell"):]
        body = body[:body.index("\n}\n")]
        self.assertIn("res.status === 200", body)
        self.assertIn("text/html", body)

    def test_a_new_deploy_reaches_the_page(self) -> None:
        self.assertIn('tellPages({ type: "shell-updated" })', self.SW)
        self.assertIn('e.data.type!=="shell-updated"', PAGE)
        self.assertIn("location.reload()", PAGE[PAGE.index('e.data.type!=="shell-updated"'):][:300])


class FlyConfigTests(unittest.TestCase):
    def test_idle_machines_suspend_rather_than_stop(self) -> None:
        fly = (ROOT / "fly.toml").read_text()
        self.assertRegex(fly, r"auto_stop_machines\s*=\s*'suspend'")
        self.assertRegex(fly, r"auto_start_machines\s*=\s*true")


if __name__ == "__main__":
    unittest.main()
