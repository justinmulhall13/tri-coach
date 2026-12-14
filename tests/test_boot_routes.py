from __future__ import annotations

import gzip
import importlib
import pathlib
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

from fastapi import APIRouter
from fastapi.testclient import TestClient

from app import assets, boot, db, hevy_connector, main


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._old_path, self._old_local = db._DB_PATH, db._local
        self._tmp = tempfile.TemporaryDirectory()
        db._DB_PATH = pathlib.Path(self._tmp.name) / "routes.db"
        db._local = threading.local()
        self.addCleanup(self._restore_db)
        # A machine with a real Hevy key would check it over the network from
        # /api/health. Tests run disconnected.
        previous = hevy_connector.connector()
        hevy_connector.reset()
        self.addCleanup(hevy_connector.configure, previous)
        # No `with`: the client must not fire the app's startup handlers.
        self.client = TestClient(main.app)

    def _restore_db(self) -> None:
        connection = getattr(db._local, "conn", None)
        if connection is not None:
            connection.close()
        db._DB_PATH, db._local = self._old_path, self._old_local
        self._tmp.cleanup()


class BootRouteTests(_Base):
    def test_one_request_returns_the_bundle_and_is_never_cached(self) -> None:
        with patch.object(boot, "bundle", return_value={"stale": True, "as_of": "x",
                                                        "rings": {}}) as bundle:
            reply = self.client.get("/api/boot")
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.json(), {"stale": True, "as_of": "x", "rings": {}})
        self.assertEqual(reply.headers["cache-control"], "no-store")
        bundle.assert_called_once_with(wait=False, fresh=False, parts=None)

    def test_wait_fresh_and_parts_are_passed_through(self) -> None:
        with patch.object(boot, "bundle", return_value={}) as bundle:
            self.client.get("/api/boot?wait=1&fresh=true&parts=rings,%20race,,")
        bundle.assert_called_once_with(wait=True, fresh=True, parts={"rings", "race"})

    def test_a_failure_is_a_502_in_json(self) -> None:
        with patch.object(boot, "bundle", side_effect=RuntimeError("no database")):
            reply = self.client.get("/api/boot")
        self.assertEqual(reply.status_code, 502)
        self.assertIn("RuntimeError", reply.json()["error"])
        self.assertEqual(reply.headers["cache-control"], "no-store")

    def test_main_gives_boot_what_it_cannot_import(self) -> None:
        self.assertIs(boot.hooks["observe_load"], main._observe_activity_revision)
        self.assertIs(boot.hooks["health"], main.health)
        self.assertTrue(callable(boot.hooks["compliance"]))
        self.assertEqual(boot.hooks["shell_version"](),
                         assets.version(main.STATIC_DIR / "index.html"))

    def test_the_plan_route_keeps_its_shape_and_names_the_plan_ends(self) -> None:
        body = self.client.get("/api/plan?start=2026-12-07&end=2026-12-13").json()
        self.assertEqual(set(body), {"summary", "days", "strength_days",
                                     "secondary_sessions", "first_date", "last_date"})

    def test_a_large_bundle_is_compressed_on_the_way_out(self) -> None:
        big = {"stale": False, "load": {"activities": [{"name": "Morning run"}] * 500}}
        with patch.object(boot, "bundle", return_value=big):
            reply = self.client.get("/api/boot", headers={"accept-encoding": "gzip"})
        self.assertEqual(reply.headers["content-encoding"], "gzip")
        self.assertEqual(reply.json(), big)


class LiveDataHeaderTests(_Base):
    def test_api_answers_default_to_no_store(self) -> None:
        reply = self.client.get("/api/race")
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.headers["cache-control"], "no-store")

    def test_a_route_that_sets_its_own_rule_keeps_it(self) -> None:
        # Coach and the calendar sync are both stubbed: this test must never
        # reach the model, Garmin or Google.
        events = [{"type": "text", "text": "x" * 4000}, {"type": "done", "result": {}}]
        with patch.object(main.coach, "chat_events", return_value=iter(events)) as chat, \
                patch.object(main, "_bg_sync") as sync:
            reply = self.client.post("/api/coach/chat/stream", json={"message": "hello"},
                                     headers={"accept-encoding": "gzip"})
        chat.assert_called_once()
        sync.assert_not_called()
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(len(reply.text.strip().splitlines()), 2)
        self.assertEqual(reply.headers["cache-control"], "no-store, no-cache, no-transform")
        # The Coach stream goes out line by line: it is never held by a compressor.
        self.assertNotIn("content-encoding", reply.headers)

    def test_the_manifest_matches_the_night_theme(self) -> None:
        reply = self.client.get("/manifest.webmanifest")
        self.assertEqual(reply.json()["background_color"], "#0A1030")
        self.assertEqual(reply.json()["theme_color"], "#0A1030")
        self.assertEqual(reply.headers["cache-control"], "public, max-age=3600")


class ShellTests(_Base):
    def test_the_shell_must_be_asked_about_every_time_but_may_be_kept(self) -> None:
        reply = self.client.get("/", headers={"accept-encoding": "gzip"})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.headers["cache-control"], "no-cache")
        self.assertNotIn("pragma", reply.headers)
        self.assertTrue(reply.headers["content-type"].startswith("text/html"))
        self.assertEqual(reply.headers["content-encoding"], "gzip")
        self.assertEqual(reply.headers["vary"], "Accept-Encoding")
        # Compressed once: the body decodes straight to the page.
        self.assertIn("<html", reply.text[:400].lower())

    def test_an_unchanged_shell_is_a_304(self) -> None:
        first = self.client.get("/", headers={"accept-encoding": "gzip"})
        again = self.client.get("/", headers={"accept-encoding": "gzip",
                                              "if-none-match": first.headers["etag"]})
        self.assertEqual(again.status_code, 304)
        self.assertEqual(again.content, b"")
        self.assertEqual(again.headers["etag"], first.headers["etag"])

    def test_the_shell_is_compressed_once_not_per_request(self) -> None:
        self.client.get("/", headers={"accept-encoding": "gzip"})
        with patch.object(assets.gzip, "compress", wraps=gzip.compress) as compress:
            for _ in range(3):
                self.client.get("/", headers={"accept-encoding": "gzip"})
            self.assertEqual(compress.call_count, 0)

    def test_health_reports_the_shell_version_the_page_can_compare(self) -> None:
        shell = self.client.get("/")
        health = self.client.get("/api/health").json()
        self.assertEqual(health["shell_version"], shell.headers["x-asset-version"])
        self.assertIn("hits", health["garmin_read_cache"])

    def test_the_service_worker_is_revalidated_and_scoped_to_the_site(self) -> None:
        reply = self.client.get("/sw.js")
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.headers["cache-control"], "no-cache")
        self.assertEqual(reply.headers["service-worker-allowed"], "/")
        self.assertIn("javascript", reply.headers["content-type"])
        self.assertIn("etag", reply.headers)

    def test_static_icons_get_a_long_cache(self) -> None:
        reply = self.client.get("/static/icon.png")
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.headers["cache-control"], assets.RARELY_CHANGES)
        versioned = self.client.get("/static/icon.png?v=abc123")
        self.assertEqual(versioned.headers["cache-control"], assets.IMMUTABLE)


class AccessGateTests(_Base):
    LANE_PATHS = ("/api/compliance", "/api/compliance/week", "/api/lifting/today",
                  "/api/stats/sports")

    def test_every_new_route_is_behind_the_access_token(self) -> None:
        with patch.object(main.config, "ACCESS_TOKEN", "s3cret"), \
                patch.object(boot, "bundle", return_value={"stale": False}):
            for path in ("/api/boot", *self.LANE_PATHS):
                reply = self.client.get(path)
                self.assertEqual(reply.status_code, 401, path)
                self.assertEqual(reply.headers["cache-control"], "no-store")
                wrong = self.client.get(path, headers={"Authorization": "Bearer nope"})
                self.assertEqual(wrong.status_code, 401, path)
            ok = self.client.get("/api/boot", headers={"Authorization": "Bearer s3cret"})
            self.assertEqual(ok.status_code, 200)
            ok = self.client.get("/api/boot", headers={"X-Access-Token": "s3cret"})
            self.assertEqual(ok.status_code, 200)
            # The shell stays open: it is useless without the token.
            self.assertEqual(self.client.get("/").status_code, 200)

    def test_the_lane_routes_are_registered_under_api(self) -> None:
        # The schema lists every served path on any FastAPI version, whether an
        # included router is flattened into `app.routes` or kept as one entry.
        paths = set(main.app.openapi()["paths"])
        for name, state in main._LANE_ROUTERS.items():
            self.assertEqual(state, "ok", name)
        for path in self.LANE_PATHS:
            self.assertIn(path, paths)
        self.assertEqual(self.client.get("/api/health").json()["routers"], main._LANE_ROUTERS)

    def test_a_lane_route_is_answered_by_its_own_module(self) -> None:
        owners = {"/api/compliance": "app.routes_compliance",
                  "/api/compliance/week": "app.routes_compliance",
                  "/api/lifting/today": "app.routes_lifting",
                  "/api/stats/sports": "app.routes_stats"}
        for path, module in owners.items():
            scope = {"type": "http", "method": "GET", "path": path, "root_path": "",
                     "query_string": b"", "headers": []}
            first = next(route for route in main.app.routes
                         if route.matches(scope)[0].name == "FULL")
            endpoint = getattr(first, "endpoint", None)
            if endpoint is not None:
                self.assertEqual(endpoint.__module__, module, path)
            else:       # kept as one included-router entry
                self.assertIs(first.original_router,
                              importlib.import_module(module).router, path)


class LaneRouterWiringTests(unittest.TestCase):
    def test_a_missing_module_never_breaks_startup(self) -> None:
        self.assertEqual(main._include_lane_router("routes_that_do_not_exist"), "missing")

    def test_a_module_that_fails_to_import_is_reported_not_raised(self) -> None:
        def explode(name: str):
            raise RuntimeError("syntax went wrong")
        with patch("importlib.import_module", side_effect=explode):
            state = main._include_lane_router("routes_broken")
        self.assertTrue(state.startswith("error: RuntimeError"), state)

    def test_a_missing_dependency_inside_a_module_is_an_error_not_missing(self) -> None:
        def explode(name: str):
            raise ImportError("No module named 'numpy'", name="numpy")
        with patch("importlib.import_module", side_effect=explode):
            state = main._include_lane_router("routes_stats")
        self.assertTrue(state.startswith("error: ImportError"), state)

    def test_a_module_without_a_router_is_reported(self) -> None:
        with patch("importlib.import_module", return_value=types.SimpleNamespace()):
            self.assertEqual(main._include_lane_router("routes_empty"), "error: no router")

    def test_routes_outside_api_are_refused_so_nothing_skips_the_gate(self) -> None:
        router = APIRouter()

        @router.get("/api/ok")
        def ok() -> dict:
            return {}

        @router.get("/open/door")
        def door() -> dict:
            return {}

        before = len(main.app.routes)
        with patch("importlib.import_module", return_value=types.SimpleNamespace(router=router)):
            state = main._include_lane_router("routes_mixed")
        self.assertEqual(state, "error: routes outside /api are not served")
        self.assertEqual(len(main.app.routes), before)


class StartupTests(unittest.TestCase):
    def _handlers(self) -> list[str]:
        return [getattr(h, "__name__", "") for h in main.app.router.on_startup]

    def test_both_startup_tasks_are_wired(self) -> None:
        self.assertIn("_startup_sync", self._handlers())
        self.assertIn("_startup_warm", self._handlers())

    def test_the_reconcile_is_armed_at_startup_and_does_not_block_serving(self) -> None:
        ran = threading.Event()
        with patch.object(main, "_bg_sync", side_effect=ran.set), \
                patch.object(main, "STARTUP_SYNC_DELAY_S", 0.05):
            started = time.monotonic()
            main._startup_sync()
            took = time.monotonic() - started
            self.assertFalse(ran.is_set())          # the handler returned first
            self.assertLess(took, 0.04)
            self.assertTrue(ran.wait(5))            # and the reconcile still runs

    def test_the_reconcile_waits_for_the_first_page_load(self) -> None:
        self.assertGreaterEqual(main.STARTUP_SYNC_DELAY_S, 5)

    def test_warm_up_runs_off_the_startup_path(self) -> None:
        gate, warmed, compressed = threading.Event(), threading.Event(), threading.Event()

        def slow_warm() -> None:
            gate.wait(5)
            warmed.set()

        with patch.object(main.config, "BOOT_WARM", True), \
                patch.object(boot, "warm", side_effect=slow_warm), \
                patch.object(assets, "warm", side_effect=lambda paths: compressed.set()):
            main._startup_warm()                    # returns while the warm-up is held
            self.assertFalse(warmed.is_set())
            gate.set()
            self.assertTrue(warmed.wait(5))
            self.assertTrue(compressed.wait(5))

    def test_warm_up_can_be_switched_off(self) -> None:
        with patch.object(main.config, "BOOT_WARM", False), \
                patch.object(boot, "warm") as warm, patch.object(assets, "warm") as compress:
            main._startup_warm()
            time.sleep(0.05)
            warm.assert_not_called()
            compress.assert_not_called()

    def test_a_failing_warm_up_is_swallowed(self) -> None:
        done = threading.Event()
        with patch.object(main.config, "BOOT_WARM", True), \
                patch.object(boot, "warm", side_effect=RuntimeError("no garmin")), \
                patch.object(assets, "warm", side_effect=lambda paths: done.set()), \
                patch("builtins.print"):
            main._startup_warm()
            self.assertTrue(done.wait(5))


class ResumeTests(unittest.TestCase):
    def setUp(self) -> None:
        saved = dict(main._clock_gap)
        self.addCleanup(lambda: main._clock_gap.update(saved))

    def test_a_steady_clock_drops_nothing(self) -> None:
        main._clock_gap["value"] = None
        with patch.object(main.garmin_source, "invalidate_read_caches") as drop:
            self.assertFalse(main._note_resume())   # first look: nothing to compare with
            self.assertFalse(main._note_resume())
            drop.assert_not_called()

    def test_a_machine_that_slept_drops_what_it_cached_before(self) -> None:
        main._note_resume()
        # Asleep for an hour: the wall clock moved on, the monotonic clock did not.
        main._clock_gap["value"] -= 3600
        with patch.object(main.garmin_source, "invalidate_read_caches") as drop, \
                patch.object(main.coach, "invalidate_context_cache") as coach_drop, \
                patch.object(boot, "mark_stale") as mark:
            self.assertTrue(main._note_resume())
            drop.assert_called_once()
            coach_drop.assert_called_once()
            mark.assert_called_once()
            self.assertFalse(main._note_resume())   # once per sleep

    def test_cache_hygiene_never_fails_a_request(self) -> None:
        main._note_resume()
        main._clock_gap["value"] -= 3600
        with patch.object(main.garmin_source, "invalidate_read_caches",
                          side_effect=RuntimeError("boom")), patch("builtins.print"):
            self.assertTrue(main._note_resume())


if __name__ == "__main__":
    unittest.main()
