from __future__ import annotations

import collections
import datetime
import json
import pathlib
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from app import boot, config, db, fitness_trend, garmin_personal, garmin_source

TZ = datetime.timezone(datetime.timedelta(hours=-8))
TODAY = datetime.date(2026, 12, 13)
NOW = datetime.datetime(2026, 12, 13, 9, 0, tzinfo=TZ)


class _Sources:
    """Scripted stand-ins for every Garmin-backed read the bundle makes."""

    def __init__(self) -> None:
        self.calls: dict[str, int] = {}
        self.fail: set[str] = set()
        self.hold = threading.Event()
        self.hold.set()
        self.readiness_score = 78
        self.insight_inputs: dict | None = None
        self.suggestion_inputs: list = []
        self.invalidated = 0
        self.backfills: list[int] = []

    def _note(self, name: str, *, local: bool = False) -> None:
        self.calls[name] = self.calls.get(name, 0) + 1
        if not local:               # a local read never waits on Garmin
            self.hold.wait(10)
        if name in self.fail:
            raise RuntimeError(f"{name} is down")

    def readiness(self):
        self._note("readiness")
        return {"date": TODAY.isoformat(), "training_readiness": {"score": self.readiness_score},
                "sleep": {"hours": 7.5}, "hrv": {"last_night_ms": 71}}

    def load(self, days=14):
        self._note("load")
        return {"period_days": days, "count": 1, "activity_revision": "rev-1",
                "activities": [{"date": TODAY.isoformat(), "sport": "run", "minutes": 50}]}

    def training_load(self):
        self._note("training_load")
        return {"load_ratio": 1.1, "acute_load": 400}

    def fitness(self):
        self._note("fitness")
        return {"vo2max_run": 58}

    def fitness_age(self):
        self._note("fitness_age")
        return {"fitness_age": None, "estimate": {"age": 24}}

    def pmc(self, days=90):
        self._note("pmc")
        return {"days": days, "series": [{"date": TODAY.isoformat(), "ctl": 60, "atl": 70, "tsb": -10}],
                "current": {"ctl": 60, "atl": 70, "tsb": -10, "ramp_7d": 2}}

    def reconcile(self, readiness, training_load, load):
        rd = dict(readiness) if isinstance(readiness, dict) else {}
        tl = dict(training_load) if isinstance(training_load, dict) else {}
        rd["freshness_check"] = tl["freshness_check"] = {"checked": True}
        return rd, tl

    def suggestion(self, readiness=None, load=None):
        self._note("suggestion", local=True)
        self.suggestion_inputs.append((readiness, load))
        return {"date": boot._today(), "has_plan": True,
                "readiness_ok": not (isinstance(readiness, dict) and readiness.get("error"))}

    def rings(self):
        self._note("rings")
        return {"sleep": {"pct": 90}, "event_ready": {"pct": 61}}

    def nudges(self):
        self._note("nudges")
        return {"nudges": []}

    def insights(self, **inputs):
        self._note("insights")
        self.insight_inputs = inputs
        return {"signals": [], "count": 0, "worst": "good"}

    def compliance(self, load=None):
        self._note("compliance")
        return {"week_start": "2026-12-07", "sessions_done": 3, "sessions_planned": 6}

    def health(self):
        self._note("health")
        return {"ok": True}

    def invalidate(self) -> None:
        self.invalidated += 1

    def backfill(self, days=30):
        self.backfills.append(days)
        return {"days": days}


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._old_path, self._old_local = db._DB_PATH, db._local
        self._tmp = tempfile.TemporaryDirectory()
        db._DB_PATH = pathlib.Path(self._tmp.name) / "boot.db"
        db._local = threading.local()
        self.addCleanup(self._restore_db)

        self.src = src = _Sources()
        self.today = TODAY
        self.now = NOW
        self.profile = "profile-a"
        patches = [
            patch.object(boot.config, "local_today", side_effect=lambda: self.today),
            patch.object(boot.config, "local_now", side_effect=lambda: self.now),
            patch.object(boot.config, "race_phase",
                         return_value={"name": "70.3", "days_remaining": 168, "phase": "base"}),
            patch.object(boot, "_profile", side_effect=lambda: self.profile),
            patch.object(boot.garmin_source, "get_readiness", side_effect=src.readiness),
            patch.object(boot.garmin_source, "get_recent_load", side_effect=src.load),
            patch.object(boot.garmin_source, "get_training_load", side_effect=src.training_load),
            patch.object(boot.garmin_source, "get_fitness_markers", side_effect=src.fitness),
            patch.object(boot.garmin_source, "get_fitness_age", side_effect=src.fitness_age),
            patch.object(boot.garmin_source, "reconcile_freshness", side_effect=src.reconcile),
            patch.object(boot.garmin_source, "invalidate_read_caches", side_effect=src.invalidate),
            patch.object(boot.garmin_source, "display_name", return_value=None),
            patch.object(boot.fitness_trend, "get_pmc", side_effect=src.pmc),
            patch.object(boot.suggest, "todays_suggestion", side_effect=src.suggestion),
            patch.object(boot.rings, "get_rings", side_effect=src.rings),
            patch.object(boot.nudges, "get_nudges", side_effect=src.nudges),
            patch.object(boot.insights, "get_insights", side_effect=src.insights),
            patch.object(boot.baselines, "record_from_readiness"),
            patch.object(boot.baselines, "backfill", side_effect=src.backfill),
            patch.object(boot.coach, "prime_context_cache"),
            patch.dict(boot.hooks, {"observe_load": None, "health": src.health,
                                    "compliance": src.compliance,
                                    "shell_version": lambda: "abc123"}),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        boot.reset()
        self.addCleanup(self._settle)

    def _restore_db(self) -> None:
        connection = getattr(db._local, "conn", None)
        if connection is not None:
            connection.close()
        db._DB_PATH, db._local = self._old_path, self._old_local
        self._tmp.cleanup()

    def _settle(self) -> None:
        """Let the background thread end before the patches come off."""
        self.src.hold.set()
        boot.wait_idle()
        boot.reset()

    def wait_idle(self) -> None:
        self.assertTrue(boot.wait_idle())
        self.assertFalse(boot.refreshing())

    def cold_start(self) -> None:
        """A new process: nothing in memory, the stored copy still on disk."""
        self.wait_idle()
        boot.reset()


class BundleTests(_Base):
    def test_the_first_answer_holds_every_part_the_home_screen_needs(self) -> None:
        out = boot.bundle()
        self.assertFalse(out["stale"])
        self.assertEqual(out["errors"], {})
        for name in (*boot.LIVE_PARTS, *boot.SNAPSHOT_PARTS):
            self.assertIn(name, out, name)
        self.assertEqual(out["race"]["days_remaining"], 168)
        self.assertEqual(out["readiness"]["training_readiness"]["score"], 78)
        self.assertEqual(out["readiness"]["freshness_check"], {"checked": True})
        self.assertEqual(out["training_load"]["freshness_check"], {"checked": True})
        self.assertEqual(out["load"]["activities"][0]["sport"], "run")
        self.assertEqual(out["fitness"], {"vo2max_run": 58})
        self.assertEqual(out["compliance"]["sessions_done"], 3)
        self.assertEqual(out["athlete"], {"display_name": None})
        self.assertEqual(out["health"], {"ok": True})
        self.assertEqual(out["shell_version"], "abc123")
        self.assertEqual(out["date"], "2026-12-13")
        self.assertEqual(out["as_of"], NOW.isoformat(timespec="seconds"))
        self.assertEqual(set(out["plan"]) >= {"summary", "days", "strength_days",
                                             "secondary_sessions", "window"}, True)

    def test_one_build_asks_each_source_once(self) -> None:
        boot.bundle()
        calls = dict(self.src.calls)
        # Today's session is local (the plan): built once with the bundle and
        # worked out again for the answer, so a plan edit shows at once.
        self.assertEqual(calls.pop("suggestion"), 2)
        self.assertEqual(calls, {name: 1 for name in (
            "readiness", "load", "training_load", "fitness", "fitness_age", "pmc",
            "rings", "nudges", "insights", "compliance", "health")})

    def test_a_fresh_bundle_still_shows_a_plan_edit_at_once(self) -> None:
        boot.bundle()
        before = self.src.calls["suggestion"]
        out = boot.bundle()   # under a minute old: served as it is, no Garmin
        self.assertFalse(out["stale"])
        self.assertEqual(self.src.calls["suggestion"], before + 1)
        self.assertEqual(self.src.calls["readiness"], 1)

    def test_signals_reuse_what_the_build_already_read(self) -> None:
        boot.bundle()
        inputs = self.src.insight_inputs
        self.assertEqual(inputs["pmc_data"]["current"]["ctl"], 60)
        self.assertEqual(inputs["training_load_data"]["load_ratio"], 1.1)
        self.assertEqual(inputs["rings_data"]["event_ready"]["pct"], 61)

    def test_the_bundle_carries_todays_fitness_numbers_without_the_chart(self) -> None:
        pmc = boot.bundle()["pmc"]
        self.assertNotIn("series", pmc)
        self.assertEqual(pmc["current"]["tsb"], -10)
        self.assertEqual(pmc["as_of"], "2026-12-13")

    def test_a_second_request_inside_the_window_builds_nothing(self) -> None:
        boot.bundle()
        again = boot.bundle()
        self.assertFalse(again["stale"])
        self.assertEqual(self.src.calls["readiness"], 1)

    def test_parts_narrows_the_answer(self) -> None:
        out = boot.bundle(parts={"rings", "race"})
        self.assertIn("rings", out)
        self.assertIn("race", out)
        self.assertNotIn("readiness", out)
        self.assertNotIn("plan", out)
        self.assertIn("as_of", out)

    def test_requests_arriving_together_share_one_build(self) -> None:
        self.src.hold.clear()
        results: list[dict] = []
        threads = [threading.Thread(target=lambda: results.append(boot.bundle()))
                   for _ in range(4)]
        for thread in threads:
            thread.start()
        time.sleep(0.1)
        self.src.hold.set()
        for thread in threads:
            thread.join(10)
        self.assertEqual(len(results), 4)
        self.assertEqual(self.src.calls["readiness"], 1)
        self.assertTrue(all(not r["stale"] for r in results))


class LastKnownSnapshotTests(_Base):
    def test_a_cold_process_answers_from_the_stored_copy_without_waiting(self) -> None:
        first = boot.bundle()
        self.cold_start()
        self.src.readiness_score = 55
        self.src.hold.clear()                       # Garmin is now slow
        self.now = NOW + datetime.timedelta(minutes=20)

        started = time.monotonic()
        out = boot.bundle()
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertTrue(out["stale"])
        self.assertTrue(out["refreshing"])
        self.assertEqual(out["as_of"], first["as_of"])
        self.assertEqual(out["age_s"], 20 * 60)
        self.assertEqual(out["readiness"]["training_readiness"]["score"], 78)
        self.assertEqual(out["pending"], [])
        # The connection report can wait on a network, so a stale answer uses
        # the stored one (the held refresh has not produced a new one yet).
        self.assertEqual(out["health"], {"ok": True})

        self.src.hold.set()
        fresh = boot.bundle(wait=True)
        self.assertFalse(fresh["stale"])
        self.assertEqual(fresh["readiness"]["training_readiness"]["score"], 55)
        self.assertEqual(fresh["age_s"], 0)

    def test_the_stored_copy_is_plain_json_under_the_profile(self) -> None:
        boot.bundle()
        stored = json.loads(db.get_meta(f"{boot.SNAPSHOT_KEY}:profile-a"))
        self.assertEqual(stored["profile"], "profile-a")
        self.assertEqual(stored["date"], "2026-12-13")
        self.assertEqual(set(stored["parts"]), set(boot.SNAPSHOT_PARTS))
        self.assertNotIn("race", stored["parts"])       # local parts are never stored
        self.assertNotIn("mono", stored)

    def test_yesterdays_recovery_is_never_shown_as_todays(self) -> None:
        boot.bundle()
        self.cold_start()
        self.today = TODAY + datetime.timedelta(days=1)
        self.now = NOW + datetime.timedelta(days=1)
        self.src.hold.clear()

        out = boot.bundle()
        self.assertTrue(out["stale"])
        self.assertFalse(out["same_day"])
        self.assertEqual(out["snapshot_date"], "2026-12-13")
        self.assertEqual(out["date"], "2026-12-14")
        self.assertEqual(sorted(out["pending"]), sorted(boot.DAY_SCOPED))
        for name in boot.DAY_SCOPED:
            self.assertIsNone(out[name], name)
        # Slow-moving records and the activity list are still worth showing.
        self.assertEqual(out["fitness"], {"vo2max_run": 58})
        self.assertEqual(out["load"]["activities"][0]["sport"], "run")
        # Today's session is worked out again for the new day, without recovery.
        self.assertEqual(out["suggestion"]["date"], "2026-12-14")
        self.assertFalse(out["suggestion"]["readiness_ok"])

    def test_a_stale_answer_works_todays_session_out_again(self) -> None:
        boot.bundle()
        self.cold_start()
        self.src.hold.clear()
        before = self.src.calls["suggestion"]
        out = boot.bundle()
        self.assertTrue(out["stale"])
        # Once for this answer; the background refresh is held and has not got there.
        self.assertEqual(self.src.calls["suggestion"], before + 1)
        readiness, load = self.src.suggestion_inputs[-1]
        self.assertEqual(readiness["training_readiness"]["score"], 78)
        self.assertEqual(load["activity_revision"], "rev-1")

    def test_another_events_copy_is_never_served(self) -> None:
        boot.bundle()
        self.cold_start()
        self.profile = "profile-b"
        self.src.readiness_score = 40
        out = boot.bundle()
        self.assertFalse(out["stale"])              # nothing stored for b: it was built
        self.assertEqual(out["readiness"]["training_readiness"]["score"], 40)
        self.assertEqual(self.src.calls["readiness"], 2)

    def test_an_unreadable_stored_copy_is_the_same_as_none(self) -> None:
        db.set_meta(f"{boot.SNAPSHOT_KEY}:profile-a", "{not json")
        out = boot.bundle()
        self.assertFalse(out["stale"])
        self.assertEqual(self.src.calls["readiness"], 1)
        db.set_meta(f"{boot.SNAPSHOT_KEY}:profile-a", json.dumps({"profile": "someone-else"}))
        self.cold_start()
        self.assertIsNone(boot._current("profile-a"))

    def test_marking_stale_keeps_the_data_and_refreshes_behind_it(self) -> None:
        boot.bundle()
        boot.mark_stale()
        self.src.hold.clear()
        out = boot.bundle()
        self.assertTrue(out["stale"])
        self.assertEqual(out["readiness"]["training_readiness"]["score"], 78)
        self.src.hold.set()
        self.wait_idle()
        self.assertEqual(self.src.calls["readiness"], 2)

    def test_warm_loads_the_stored_copy_and_starts_a_refresh(self) -> None:
        boot.bundle()
        self.cold_start()
        self.src.hold.clear()
        boot.warm()
        self.assertTrue(boot.refreshing())
        self.assertIsNotNone(boot._state["snapshot"])
        self.src.hold.set()
        self.wait_idle()
        self.assertEqual(self.src.calls["readiness"], 2)


class FailureIsolationTests(_Base):
    def test_one_dead_read_does_not_blank_the_rest(self) -> None:
        self.src.fail = {"readiness", "fitness_age"}
        out = boot.bundle()
        self.assertEqual(set(out["errors"]), {"readiness", "fitness_age"})
        self.assertIn("RuntimeError", out["errors"]["readiness"])
        self.assertIn("error", out["readiness"])
        self.assertEqual(out["fitness"], {"vo2max_run": 58})
        self.assertEqual(out["rings"]["event_ready"]["pct"], 61)
        self.assertEqual(out["load"]["count"], 1)
        # Today's session is still worked out, without a recovery signal.
        self.assertFalse(out["suggestion"]["readiness_ok"])

    def test_a_failed_refresh_keeps_todays_last_good_value_and_says_so(self) -> None:
        first = boot.bundle()
        self.src.fail = {"readiness"}
        self.now = NOW + datetime.timedelta(minutes=5)
        out = boot.bundle(fresh=True)
        self.assertEqual(out["readiness"]["training_readiness"]["score"], 78)
        self.assertIn("readiness", out["errors"])
        self.assertEqual(out["part_as_of"]["readiness"], first["as_of"])
        self.assertEqual(out["part_as_of"]["load"], out["as_of"])

    def test_only_slow_moving_records_stand_in_across_a_day(self) -> None:
        boot.bundle()
        self.cold_start()
        self.today = TODAY + datetime.timedelta(days=1)
        self.now = NOW + datetime.timedelta(days=1)
        self.src.fail = {"readiness", "fitness"}
        out = boot.bundle(wait=True)
        self.assertEqual(out["fitness"], {"vo2max_run": 58})        # yesterday's VO2max stands in
        self.assertIn("error", out["readiness"])                    # yesterday's recovery does not
        self.assertEqual(set(out["errors"]), {"readiness", "fitness"})

    def test_a_bundle_with_a_failed_part_is_retried_sooner(self) -> None:
        self.src.fail = {"fitness"}
        boot.bundle()
        snapshot = boot._state["snapshot"]
        self.assertTrue(boot._is_fresh(snapshot, "2026-12-13"))
        snapshot["mono"] -= boot.ERROR_RETRY_S + 1
        snapshot["wall"] -= boot.ERROR_RETRY_S + 1
        self.assertFalse(boot._is_fresh(snapshot, "2026-12-13"))

    def test_a_clean_bundle_is_fresh_for_the_full_window_on_both_clocks(self) -> None:
        boot.bundle()
        snapshot = boot._state["snapshot"]
        snapshot["mono"] -= boot.ERROR_RETRY_S + 1
        snapshot["wall"] -= boot.ERROR_RETRY_S + 1
        self.assertTrue(boot._is_fresh(snapshot, "2026-12-13"))
        # A resumed machine: the monotonic clock stood still, the wall clock did not.
        snapshot["wall"] -= 3600
        self.assertFalse(boot._is_fresh(snapshot, "2026-12-13"))
        self.assertFalse(boot._is_fresh(snapshot, "2026-12-14"))

    def test_everything_failing_still_answers_in_the_same_shape(self) -> None:
        self.src.fail = {"readiness", "load", "training_load", "fitness", "fitness_age", "pmc",
                         "suggestion", "rings", "nudges", "insights", "compliance", "health"}
        out = boot.bundle()
        for name in boot.SNAPSHOT_PARTS:
            self.assertIn("error", out[name], name)
        self.assertEqual(out["race"]["days_remaining"], 168)
        self.assertIn("days", out["plan"])

    def test_a_refresh_that_never_returns_does_not_block_the_next_one(self) -> None:
        self.src.hold.clear()
        boot.refresh_async()
        stuck = boot._flight["current"]
        self.assertIs(boot.refresh_async(), stuck["done"])          # still one at a time
        stuck["started"] -= boot.FLIGHT_MAX_S + 1
        replacement = boot.refresh_async()
        self.assertIsNot(replacement, stuck["done"])
        self.src.hold.set()
        self.assertTrue(replacement.wait(10))
        stuck["thread"].join(10)
        self.assertFalse(stuck["thread"].is_alive())


class ExplicitRefreshTests(_Base):
    def test_fresh_drops_the_shared_garmin_answers_and_rebuilds(self) -> None:
        boot.bundle()
        self.src.readiness_score = 64
        out = boot.bundle(fresh=True)
        self.assertEqual(self.src.invalidated, 1)
        self.assertFalse(out["stale"])
        self.assertEqual(out["readiness"]["training_readiness"]["score"], 64)
        self.assertEqual(self.src.calls["readiness"], 2)

    def test_recent_days_are_backfilled_once_a_day_after_a_refresh(self) -> None:
        boot.bundle()
        self.wait_idle()
        boot.bundle(fresh=True)
        self.wait_idle()
        self.assertEqual(self.src.backfills, [7])


class StaleAnswerIsLocalTests(unittest.TestCase):
    """The instant answer is built from the stored copy and the local database only."""

    def setUp(self) -> None:
        self._old_path, self._old_local = db._DB_PATH, db._local
        self._tmp = tempfile.TemporaryDirectory()
        db._DB_PATH = pathlib.Path(self._tmp.name) / "stale.db"
        db._local = threading.local()
        self.addCleanup(self._restore_db)
        self.garmin = patch.object(boot.garmin_source, "get_client",
                                   side_effect=AssertionError("Garmin was asked"))
        self.refresh = patch.object(boot, "refresh_async", return_value=threading.Event())
        for patcher in (
            patch.object(boot.config, "local_today", return_value=TODAY),
            patch.object(boot.config, "local_now", return_value=NOW),
            patch.object(boot, "_profile", return_value="profile-a"),
            patch.dict(boot.hooks, {"observe_load": None, "compliance": None,
                                    "health": lambda: self.fail("health was asked"),
                                    "shell_version": lambda: "abc123"}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.get_client = self.garmin.start()
        self.addCleanup(self.garmin.stop)
        self.refresh_async = self.refresh.start()
        self.addCleanup(self.refresh.stop)
        boot.reset()
        self.addCleanup(boot.reset)

    def _restore_db(self) -> None:
        connection = getattr(db._local, "conn", None)
        if connection is not None:
            connection.close()
        db._DB_PATH, db._local = self._old_path, self._old_local
        self._tmp.cleanup()

    def test_a_cold_answer_reads_no_network_at_all(self) -> None:
        stored = {
            "profile": "profile-a", "date": "2026-12-13", "as_of": "2026-12-13T07:00:00-08:00",
            "errors": {}, "part_as_of": {},
            "parts": {
                "readiness": {"training_readiness": {"score": 30}, "sleep": {"hours": 5.0},
                              "hrv": {"status": "LOW"}},
                "load": {"activities": [{"date": "2026-12-13", "sport": "swim", "minutes": 40,
                                         "km": 2.0}]},
                "health": {"sources": {"hevy": {"connected": True}}},
                "rings": {"event_ready": {"pct": 61}},
            },
        }
        db.set_meta(f"{boot.SNAPSHOT_KEY}:profile-a", json.dumps(stored))
        out = boot.bundle()
        self.get_client.assert_not_called()
        self.refresh_async.assert_called_once()
        self.assertTrue(out["stale"])
        self.assertEqual(out["as_of"], "2026-12-13T07:00:00-08:00")
        self.assertEqual(out["age_s"], 2 * 3600)
        self.assertEqual(out["rings"], {"event_ready": {"pct": 61}})
        self.assertEqual(out["health"], {"sources": {"hevy": {"connected": True}}})
        self.assertIsNone(out["fitness"])                   # never stored: not invented
        # Today's session really is worked out again, from the stored inputs.
        self.assertEqual(out["suggestion"]["date"], "2026-12-13")
        self.assertEqual(out["suggestion"]["readiness_signal"]["level"], "poor")
        self.assertTrue(out["suggestion"]["completed"]["verified"])
        self.assertEqual(out["suggestion"]["completed"]["totals"]["minutes"], 40)
        self.assertEqual(out["plan"]["window"], {"start": "2026-11-30", "end": "2026-12-27"})


def _scripted_garmin(calls: collections.Counter) -> object:
    """A client with a real method for every shared read, counting each call."""

    def make(name: str):
        def method(self, *args, **kwargs):
            calls[(name, args, tuple(sorted(kwargs.items())))] += 1
            time.sleep(0.005)               # long enough for callers to overlap
            if name == "get_activities":
                start = args[0] if args else 0
                limit = args[1] if len(args) > 1 else 20
                rows = []
                for i in range(start, min(start + limit, 420)):
                    day = TODAY - datetime.timedelta(days=i)
                    rows.append({
                        "activityId": 9000 - i, "activityName": "Run",
                        "startTimeLocal": f"{day.isoformat()} 07:00:00",
                        "startTimeGMT": f"{day.isoformat()} 15:00:00",
                        "activityType": {"typeKey": "running"}, "duration": 3600,
                        "distance": 10000, "activityTrainingLoad": 70})
                return rows
            if name == "get_sleep_data":
                return {"dailySleepDTO": {"sleepTimeSeconds": 27000,
                                          "sleepScores": {"overall": {"value": 80}}}}
            if name == "get_hrv_data":
                return {"hrvSummary": {"lastNightAvg": 70, "weeklyAvg": 68,
                                       "status": "BALANCED"}}
            if name == "get_max_metrics":
                return [{"generic": {"vo2MaxValue": 58, "calendarDate": args[0]}}]
            return {}
        method.__name__ = name
        return method

    class Garmin:
        def __init__(self) -> None:
            self.full_name = "Sam Example"      # set at login, as garminconnect does

        def __getattr__(self, name: str):
            if name.startswith("_"):
                raise AttributeError(name)
            return lambda *args, **kwargs: None

    for name in garmin_source._READ_TTL_S:
        setattr(Garmin, name, make(name))
    return garmin_source._install_read_cache(Garmin())


class OnePageLoadTests(unittest.TestCase):
    """The real build, against a scripted Garmin: nothing is asked for twice."""

    def setUp(self) -> None:
        self._old_path, self._old_local = db._DB_PATH, db._local
        self._tmp = tempfile.TemporaryDirectory()
        db._DB_PATH = pathlib.Path(self._tmp.name) / "load.db"
        db._local = threading.local()
        self.addCleanup(self._restore_db)
        garmin_source.invalidate_read_caches()
        self.addCleanup(garmin_source.invalidate_read_caches)
        self.calls: collections.Counter = collections.Counter()
        client = _scripted_garmin(self.calls)
        for patcher in (
            patch.object(config, "local_today", return_value=TODAY),
            patch.object(config, "local_now", return_value=NOW),
            patch.object(config, "ATHLETE_NAME", ""),
            patch.object(garmin_source, "get_client", return_value=client),
            patch.object(garmin_source, "_legacy", client),
            patch.object(garmin_personal, "enabled", return_value=False),
            patch.object(boot.baselines, "backfill"),
            patch.object(boot.coach, "prime_context_cache"),
            patch.dict(boot.hooks, {"observe_load": None, "compliance": None,
                                    "health": lambda: {"ok": True},
                                    "shell_version": lambda: "abc123"}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        boot.reset()
        self.addCleanup(self._settle)

    def _restore_db(self) -> None:
        connection = getattr(db._local, "conn", None)
        if connection is not None:
            connection.close()
        db._DB_PATH, db._local = self._old_path, self._old_local
        self._tmp.cleanup()

    def _settle(self) -> None:
        boot.wait_idle()
        boot.reset()

    def repeated(self) -> dict:
        return {key[:2]: count for key, count in self.calls.items() if count > 1}

    def test_building_the_bundle_never_repeats_a_garmin_call(self) -> None:
        out = boot.bundle()
        self.assertFalse(out["stale"])
        self.assertEqual(self.repeated(), {})
        self.assertGreater(sum(self.calls.values()), 5)
        # The pieces that only read Garmin all came back whole.
        for name in ("readiness", "load", "training_load", "fitness", "pmc"):
            self.assertNotIn(name, out["errors"], out["errors"])
        self.assertEqual(out["readiness"]["sleep"]["hours"], 7.5)
        self.assertEqual(len(out["readiness"]["hrv"]["series_7d"]), 7)
        self.assertEqual(out["load"]["count"], 15)          # today and the 14 days before
        self.assertEqual(out["pmc"]["history"]["lookback_days"], 258)
        self.assertTrue(out["pmc"]["history"]["complete"])
        self.assertEqual(out["athlete"], {"display_name": "Sam"})

    def test_the_old_routes_reads_are_answered_from_the_same_fetches(self) -> None:
        boot.bundle()
        asked = sum(self.calls.values())
        # What the page used to ask for one request at a time.
        garmin_source.get_readiness()
        garmin_source.get_recent_load(14)
        garmin_source.get_training_load()
        garmin_source.get_fitness_markers()
        fitness_trend.get_pmc(90)
        boot.suggest.todays_suggestion()
        boot.rings.get_rings()
        boot.insights.get_insights()
        self.assertEqual(sum(self.calls.values()), asked)
        self.assertEqual(self.repeated(), {})


class PlanWindowTests(unittest.TestCase):
    def test_the_window_is_last_week_through_two_weeks_ahead(self) -> None:
        # 2026-12-13 is a Sunday: this week began Monday the 7th.
        self.assertEqual(boot.plan_window(TODAY), ("2026-11-30", "2026-12-27"))
        self.assertEqual(boot.plan_window(datetime.date(2026, 12, 14)),
                         ("2026-12-07", "2026-12-28"))


if __name__ == "__main__":
    unittest.main()
