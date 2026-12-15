from __future__ import annotations

import datetime
import pathlib
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from app import db, garmin_source


TODAY = datetime.date(2026, 12, 13)
NOW = datetime.datetime(2026, 12, 13, 9, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-8)))


class _Garmin:
    """A stand-in with real methods, so the read cache has something to wrap."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.fail = False
        self.delay = 0.0
        self.total = 100

    def _note(self, *call) -> None:
        self.calls.append(call)
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("garmin is down")

    def get_activities(self, start=0, limit=20):
        self._note("get_activities", start, limit)
        rows = []
        for i in range(start, min(start + limit, self.total)):
            day = TODAY - datetime.timedelta(days=i)
            rows.append({"activityId": 1000 - i, "startTimeLocal": f"{day.isoformat()} 07:00:00",
                         "activityType": {"typeKey": "running"}, "duration": 3600,
                         "distance": 10000, "activityTrainingLoad": 70})
        return rows

    def get_sleep_data(self, cdate):
        self._note("get_sleep_data", cdate)
        return {"dailySleepDTO": {"sleepTimeSeconds": 8 * 3600}}

    def get_max_metrics(self, cdate):
        self._note("get_max_metrics", cdate)
        return [{"generic": {"vo2MaxValue": 60, "calendarDate": cdate}}]

    def get_activity(self, activity_id):
        self._note("get_activity", activity_id)
        return {"activityId": activity_id}


def _count(client: _Garmin, name: str) -> int:
    return sum(1 for call in client.calls if call[0] == name)


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        for target, value in ((garmin_source.config, TODAY),):
            patcher = patch.object(target, "local_today", return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(garmin_source.config, "local_now", return_value=NOW)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(garmin_source.invalidate_read_caches)
        saved = dict(garmin_source._LAST_ACTIVITIES)
        self.addCleanup(lambda: garmin_source._LAST_ACTIVITIES.update(saved))
        garmin_source._LAST_ACTIVITIES.update({"client": None, "rows": None, "fetched_at": None})
        garmin_source.invalidate_read_caches()


class SharedReadCacheTests(_Base):
    def test_a_second_read_inside_the_window_does_not_reach_garmin(self) -> None:
        client = garmin_source._install_read_cache(_Garmin())
        first = client.get_sleep_data("2026-12-13")
        second = client.get_sleep_data("2026-12-13")
        self.assertEqual(first, second)
        self.assertEqual(_count(client, "get_sleep_data"), 1)
        client.get_sleep_data("2026-12-12")            # another day is another record
        self.assertEqual(_count(client, "get_sleep_data"), 2)

    def test_callers_arriving_together_share_one_fetch(self) -> None:
        client = garmin_source._install_read_cache(_Garmin())
        client.delay = 0.05
        results: list = []
        threads = [threading.Thread(target=lambda: results.append(client.get_activities(0, 100)))
                   for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(results), 8)
        self.assertEqual(_count(client, "get_activities"), 1)

    def test_each_caller_gets_its_own_copy(self) -> None:
        client = garmin_source._install_read_cache(_Garmin())
        first = client.get_sleep_data("2026-12-13")
        first["dailySleepDTO"]["sleepTimeSeconds"] = 1
        self.assertEqual(client.get_sleep_data("2026-12-13")["dailySleepDTO"]["sleepTimeSeconds"],
                         8 * 3600)

    def test_a_shorter_activity_page_is_cut_from_a_longer_one_already_held(self) -> None:
        client = garmin_source._install_read_cache(_Garmin())
        hundred = client.get_activities(0, 100)
        thirty = client.get_activities(0, 30)
        self.assertEqual(thirty, hundred[:30])
        self.assertEqual(_count(client, "get_activities"), 1)
        client.get_activities(100, 300)                # an older page is its own read
        self.assertEqual(_count(client, "get_activities"), 2)

    def test_a_failure_is_shared_briefly_and_never_kept_as_an_answer(self) -> None:
        client = garmin_source._install_read_cache(_Garmin())
        client.fail = True
        with self.assertRaises(RuntimeError):
            client.get_sleep_data("2026-12-13")
        with self.assertRaises(RuntimeError):
            client.get_sleep_data("2026-12-13")
        self.assertEqual(_count(client, "get_sleep_data"), 1)   # the queue did not retry
        client.fail = False
        garmin_source.invalidate_read_caches()
        self.assertIn("dailySleepDTO", client.get_sleep_data("2026-12-13"))

    def test_an_expired_answer_is_fetched_again(self) -> None:
        client = garmin_source._install_read_cache(_Garmin())
        client.get_sleep_data("2026-12-13")
        cache = client._tc_read_cache
        for slot in cache._slots.values():
            slot.wall -= 10_000                        # the wall clock moved on (a resume)
        client.get_sleep_data("2026-12-13")
        self.assertEqual(_count(client, "get_sleep_data"), 2)

    def test_settled_days_are_held_longer_than_today(self) -> None:
        ttl = garmin_source._read_ttl
        self.assertEqual(ttl("get_max_metrics", ("2026-12-13",)), 900)
        self.assertEqual(ttl("get_sleep_data", ("2026-12-13",)), 120)
        self.assertEqual(ttl("get_sleep_data", ("2026-12-12",)), garmin_source._READ_TTL_YESTERDAY_S)
        self.assertEqual(ttl("get_sleep_data", ("2026-12-01",)), garmin_source._READ_TTL_SETTLED_S)
        # A range that still includes today moves like today.
        self.assertEqual(ttl("get_body_battery", ("2026-12-12", "2026-12-13")), 60)
        self.assertEqual(ttl("get_activities", (0, 100)), 60)

    def test_only_listed_reads_are_shared(self) -> None:
        client = garmin_source._install_read_cache(_Garmin())
        client.get_activity(7)
        client.get_activity(7)
        self.assertEqual(_count(client, "get_activity"), 2)

    def test_a_test_double_is_left_alone(self) -> None:
        double = MagicMock(name="garminconnect")
        self.assertIs(garmin_source._install_read_cache(double), double)
        double.get_sleep_data("2026-12-13")
        double.get_sleep_data("2026-12-13")
        self.assertEqual(double.get_sleep_data.call_count, 2)
        sentinel = object()
        self.assertIs(garmin_source._install_read_cache(sentinel), sentinel)

    def test_invalidate_sends_the_next_read_to_garmin(self) -> None:
        client = garmin_source._install_read_cache(_Garmin())
        client.get_sleep_data("2026-12-13")
        garmin_source.invalidate_read_caches()
        client.get_sleep_data("2026-12-13")
        self.assertEqual(_count(client, "get_sleep_data"), 2)

    def test_one_page_load_asks_for_the_activity_list_once(self) -> None:
        client = garmin_source._install_read_cache(_Garmin())
        with patch.object(garmin_source, "get_client", return_value=client), \
                patch.object(db, "get_manual_activities", return_value=[]):
            for days in (14, 3, 2, 7, 14):
                garmin_source.get_recent_load(days)
        self.assertEqual(_count(client, "get_activities"), 1)


class RecentLoadFailureTests(_Base):
    def _load(self, client, days=14):
        with patch.object(garmin_source, "get_client", return_value=client), \
                patch.object(db, "get_manual_activities", return_value=[]):
            return garmin_source.get_recent_load(days)

    def test_a_failed_pull_with_nothing_to_fall_back_on_raises(self) -> None:
        client = _Garmin()
        client.fail = True
        with self.assertRaises(garmin_source.GarminReadError):
            self._load(client)

    def test_a_failed_pull_shows_the_last_sync_marked_stale(self) -> None:
        client = _Garmin()
        good = self._load(client)
        self.assertNotIn("stale", good)
        client.fail = True
        stale = self._load(client)
        self.assertTrue(stale["stale"])
        self.assertIn("did not answer", stale["stale_reason"])
        self.assertEqual(stale["stale_since"], good["fetched_at"])
        # Same activities, same fingerprint: nothing reads as a new workout.
        self.assertEqual(stale["activity_revision"], good["activity_revision"])
        self.assertEqual(stale["count"], good["count"])

    def test_an_empty_answer_is_an_answer(self) -> None:
        client = _Garmin()
        client.total = 0
        load = self._load(client)
        self.assertEqual(load["activities"], [])
        self.assertNotIn("stale", load)

    def test_another_clients_list_is_never_used_as_a_fallback(self) -> None:
        self._load(_Garmin())
        other = _Garmin()
        other.fail = True
        with self.assertRaises(garmin_source.GarminReadError):
            self._load(other)


class ActivityHistoryTests(_Base):
    def _history(self, client, days):
        with patch.object(garmin_source, "get_client", return_value=client):
            return garmin_source.activity_history(days)

    def test_a_short_window_stops_at_the_newest_page(self) -> None:
        client = _Garmin()
        client.total = 500
        history = self._history(client, 30)
        self.assertEqual(client.calls, [("get_activities", 0, 100)])
        self.assertEqual(len(history["activities"]), 31)
        self.assertTrue(history["complete"])

    def test_a_long_window_pages_back_until_it_is_covered(self) -> None:
        client = _Garmin()
        client.total = 900
        history = self._history(client, 348)
        self.assertEqual([c[1:] for c in client.calls], [(0, 100), (100, 300)])
        self.assertEqual(len(history["activities"]), 349)
        self.assertEqual(history["from"], "2025-12-30")
        self.assertTrue(history["complete"])

    def test_older_pages_are_kept_until_a_new_activity_arrives(self) -> None:
        client = _Garmin()
        client.total = 900
        self._history(client, 348)
        self._history(client, 348)
        self.assertEqual(sum(1 for c in client.calls if c[1] == 100), 1)
        original = client.get_activities

        def shifted(start=0, limit=20):
            rows = original(start, limit)
            if start == 0:
                rows = [{"activityId": 5000, "startTimeLocal": "2026-12-13 18:00:00",
                         "activityTrainingLoad": 30}, *rows[:-1]]
            return rows
        client.get_activities = shifted
        self._history(client, 348)
        self.assertEqual(sum(1 for c in client.calls if c[1] == 100), 2)

    def test_history_that_runs_out_is_complete(self) -> None:
        client = _Garmin()
        client.total = 150
        history = self._history(client, 348)
        self.assertEqual(len(history["activities"]), 150)
        self.assertTrue(history["complete"])
        self.assertEqual(history["oldest_fetched"], "2026-07-17")

    def test_a_dead_garmin_raises(self) -> None:
        client = _Garmin()
        client.fail = True
        with self.assertRaises(RuntimeError):
            self._history(client, 90)


class SleepDetailTests(_Base):
    RAW = {
        "dailySleepDTO": {
            "sleepTimeSeconds": 7 * 3600 + 30 * 60,
            "deepSleepSeconds": 5400, "remSleepSeconds": 6300,
            "lightSleepSeconds": 15300, "awakeSleepSeconds": 1800,
            # 2026-12-13 06:30 UTC to 14:30 UTC: 22:30 to 06:30 in Vancouver.
            "sleepStartTimestampGMT": 1797143400000, "sleepEndTimestampGMT": 1797172200000,
            "awakeCount": 2, "avgSleepStress": 14.0, "averageRespirationValue": 13.5,
            "sleepScores": {"overall": {"value": 84}},
            "sleepNeed": {"baseline": 480, "actual": 500},
        },
        "sleepLevels": [
            {"startGMT": "2026-12-13T06:30:00.0", "endGMT": "2026-12-13T07:10:00.0", "activityLevel": 1.0},
            {"startGMT": "2026-12-13T07:10:00.0", "endGMT": "2026-12-13T08:00:00.0", "activityLevel": 0.0},
            {"startGMT": "2026-12-13T08:00:00.0", "endGMT": "2026-12-13T08:05:00.0", "activityLevel": 3.0},
            {"startGMT": "2026-12-13T08:05:00.0", "endGMT": "2026-12-13T09:00:00.0", "activityLevel": 2.0},
        ],
        "restlessMomentsCount": 31, "avgOvernightHrv": 71.0,
    }

    def setUp(self) -> None:
        super().setUp()
        patcher = patch.object(garmin_source.config, "local_now", return_value=datetime.datetime(
            2026, 12, 13, 9, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-8))))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_fields_readiness_always_had_are_unchanged(self) -> None:
        sleep = garmin_source._sleep_summary(self.RAW, "2026-12-13")
        self.assertEqual(sleep["hours"], 7.5)
        self.assertEqual(sleep["score"], 84)
        self.assertEqual(sleep["deep_h"], 1.5)
        self.assertEqual(sleep["rem_h"], 1.75)
        self.assertEqual(sleep["date"], "2026-12-13")

    def test_bedtime_wake_stages_and_counts_come_from_the_same_record(self) -> None:
        sleep = garmin_source._sleep_summary(self.RAW, "2026-12-13")
        self.assertEqual(sleep["bedtime"], "2026-12-12T22:30-08:00")
        self.assertEqual(sleep["wake_time"], "2026-12-13T06:30-08:00")
        self.assertEqual(sleep["time_in_bed_h"], 8.0)
        self.assertEqual(sleep["light_h"], 4.25)
        self.assertEqual(sleep["awake_h"], 0.5)
        self.assertEqual(sleep["awakenings"], 2)
        self.assertEqual(sleep["restless_moments"], 31)
        self.assertEqual(sleep["avg_overnight_hrv_ms"], 71.0)
        self.assertEqual([b["stage"] for b in sleep["stages"]], ["light", "deep", "awake", "rem"])
        self.assertEqual(sleep["stages"][0], {
            "stage": "light", "start": "2026-12-12T22:30:00-08:00",
            "end": "2026-12-12T23:10:00-08:00", "minutes": 40.0})

    def test_worked_out_values_are_named_as_such(self) -> None:
        sleep = garmin_source._sleep_summary(self.RAW, "2026-12-13")
        self.assertEqual(sleep["efficiency_pct"], 94)          # 7.5 h asleep of 8 h in bed
        self.assertEqual(sleep["need_h"], 8.33)
        self.assertEqual(sleep["need_baseline_h"], 8.0)
        self.assertEqual(sleep["pct_of_need"], 90)             # 450 min of 500
        self.assertEqual(sleep["derived"], ["efficiency_pct", "pct_of_need"])

    def test_what_garmin_did_not_send_is_none_not_a_guess(self) -> None:
        sleep = garmin_source._sleep_summary(
            {"dailySleepDTO": {"sleepTimeSeconds": 6 * 3600}}, "2026-12-13")
        self.assertEqual(sleep["hours"], 6.0)
        for key in ("bedtime", "wake_time", "time_in_bed_h", "efficiency_pct", "awakenings",
                    "stages", "need_h", "pct_of_need", "restless_moments", "light_h"):
            self.assertIsNone(sleep[key], key)
        self.assertEqual(sleep["derived"], [])
        empty = garmin_source._sleep_summary(None, "2026-12-13")
        self.assertIsNone(empty["hours"])
        self.assertIsNone(empty["stages"])

    def test_awakenings_fall_back_to_the_timeline(self) -> None:
        raw = {"dailySleepDTO": dict(self.RAW["dailySleepDTO"]), "sleepLevels": self.RAW["sleepLevels"]}
        del raw["dailySleepDTO"]["awakeCount"]
        self.assertEqual(garmin_source._sleep_summary(raw, "2026-12-13")["awakenings"], 1)

    def test_sleep_detail_reads_one_night(self) -> None:
        client = MagicMock()
        client.get_sleep_data.return_value = self.RAW
        with patch.object(garmin_source, "get_client", return_value=client):
            detail = garmin_source.get_sleep_detail("2026-12-13")
        client.get_sleep_data.assert_called_once_with("2026-12-13")
        self.assertEqual(detail["hours"], 7.5)
        self.assertEqual(detail["provider"], "Garmin")

    def test_an_official_record_without_stages_is_filled_from_the_fuller_one(self) -> None:
        from app import garmin_personal
        legacy = MagicMock()
        legacy.get_sleep_data.return_value = self.RAW
        hybrid = garmin_personal.HybridClient(lambda: legacy)
        # The official record is the DTO alone, and here it has a different score.
        official = {"dailySleepDTO": {"sleepTimeSeconds": 7 * 3600 + 30 * 60,
                                      "sleepScores": {"overall": {"value": 80}},
                                      "restlessMomentsCount": 12}}
        hybrid.get_sleep_data = lambda day: official
        with patch.object(garmin_source, "get_client", return_value=hybrid), \
                patch.object(garmin_source, "_legacy_client", return_value=legacy):
            detail = garmin_source.get_sleep_detail("2026-12-13")
        legacy.get_sleep_data.assert_called_once_with("2026-12-13")
        self.assertEqual(detail["score"], 80)                   # what was read is kept
        self.assertEqual(detail["restless_moments"], 12)        # found inside the DTO
        self.assertEqual(len(detail["stages"]), 4)              # what was missing is filled
        self.assertEqual(detail["bedtime"], "2026-12-12T22:30-08:00")
        self.assertEqual(detail["efficiency_pct"], 94)
        self.assertIn("efficiency_pct", detail["derived"])

    def test_the_fuller_record_is_not_read_when_nothing_is_missing(self) -> None:
        from app import garmin_personal
        legacy = MagicMock()
        hybrid = garmin_personal.HybridClient(lambda: legacy)
        hybrid.get_sleep_data = lambda day: self.RAW
        with patch.object(garmin_source, "get_client", return_value=hybrid), \
                patch.object(garmin_source, "_legacy_client", return_value=legacy):
            detail = garmin_source.get_sleep_detail("2026-12-13")
        legacy.get_sleep_data.assert_not_called()
        self.assertEqual(len(detail["stages"]), 4)

    def test_a_night_with_no_record_does_not_go_looking_for_stages(self) -> None:
        from app import garmin_personal
        legacy = MagicMock()
        hybrid = garmin_personal.HybridClient(lambda: legacy)
        hybrid.get_sleep_data = lambda day: {"dailySleepDTO": {}}
        with patch.object(garmin_source, "get_client", return_value=hybrid), \
                patch.object(garmin_source, "_legacy_client", return_value=legacy):
            detail = garmin_source.get_sleep_detail("2026-12-13")
        legacy.get_sleep_data.assert_not_called()
        self.assertIsNone(detail["hours"])
        self.assertIsNone(detail["stages"])

    def test_hrv_carries_garmins_own_balanced_range(self) -> None:
        hrv = garmin_source._hrv_summary({"hrvSummary": {
            "lastNightAvg": 71, "weeklyAvg": 68, "status": "BALANCED", "lastNight5MinHigh": 98,
            "baseline": {"balancedLow": 60, "balancedUpper": 80}, "feedbackPhrase": "HRV_BALANCED_2"}})
        self.assertEqual(hrv, {"last_night_ms": 71, "weekly_ms": 68, "status": "BALANCED",
                               "five_min_high_ms": 98, "baseline_low_ms": 60,
                               "baseline_high_ms": 80, "feedback": "HRV_BALANCED_2"})
        self.assertIsNone(garmin_source._hrv_summary(None)["last_night_ms"])


class HrvSeriesTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        self._old_path, self._old_local = db._DB_PATH, db._local
        self._tmp = tempfile.TemporaryDirectory()
        db._DB_PATH = pathlib.Path(self._tmp.name) / "hrv.db"
        db._local = threading.local()
        patcher = patch.object(db.config, "local_today", return_value=TODAY)
        patcher.start()
        self.addCleanup(patcher.stop)
        garmin_source._HRV_ASKED.clear()

    def tearDown(self) -> None:
        connection = getattr(db._local, "conn", None)
        if connection is not None:
            connection.close()
        db._DB_PATH, db._local = self._old_path, self._old_local
        self._tmp.cleanup()

    def test_seven_days_oldest_first_with_gaps_left_empty(self) -> None:
        db.upsert_wellness("2026-12-09", {"hrv_ms": 64})
        db.upsert_wellness("2026-12-12", {"hrv_ms": 70})
        series = garmin_source.get_hrv_series(7, tonight=72)
        self.assertEqual([p["date"] for p in series["points"]],
                         [f"2026-12-{d:02d}" for d in range(7, 14)])
        self.assertEqual([p["hrv_ms"] for p in series["points"]],
                         [None, None, 64, None, None, 70, 72])
        self.assertEqual(series["missing_dates"],
                         ["2026-12-07", "2026-12-08", "2026-12-10", "2026-12-11"])

    def test_reading_the_series_never_reaches_garmin_unless_asked(self) -> None:
        with patch.object(garmin_source, "get_client",
                          side_effect=AssertionError("no Garmin call")):
            garmin_source.get_hrv_series(7)

    def test_gaps_are_asked_for_once_and_stored(self) -> None:
        db.upsert_wellness("2026-12-12", {"hrv_ms": 70})
        client = MagicMock()
        client.get_hrv_data.side_effect = lambda day: (
            {"hrvSummary": {"lastNightAvg": 61}} if day == "2026-12-10" else {})
        with patch.object(garmin_source, "get_client", return_value=client):
            first = garmin_source.get_hrv_series(7, fill_gaps=True)
            asked = client.get_hrv_data.call_count
            garmin_source.get_hrv_series(7, fill_gaps=True)
        self.assertEqual(asked, 5)                      # six past days, one already stored
        self.assertEqual(client.get_hrv_data.call_count, asked)   # empty days are not re-asked
        by_date = {p["date"]: p["hrv_ms"] for p in first["points"]}
        self.assertEqual(by_date["2026-12-10"], 61)
        self.assertEqual({r["date"]: r["hrv_ms"] for r in db.get_wellness(7)}["2026-12-10"], 61)


class DisplayNameTests(unittest.TestCase):
    def test_no_name_is_configured_in_source(self) -> None:
        with patch.object(garmin_source.config, "ATHLETE_NAME", ""), \
                patch.object(garmin_source, "_legacy", None), \
                patch.object(garmin_source, "_client", None):
            self.assertIsNone(garmin_source.display_name())

    def test_the_configured_first_name_wins(self) -> None:
        with patch.object(garmin_source.config, "ATHLETE_NAME", "Sam Example"):
            self.assertEqual(garmin_source.display_name(), "Sam")

    def test_an_open_garmin_session_supplies_the_name_without_a_login(self) -> None:
        class Session:
            def __init__(self) -> None:
                self.full_name = "Alex Rider"
        with patch.object(garmin_source.config, "ATHLETE_NAME", ""), \
                patch.object(garmin_source, "_legacy", Session()), \
                patch.object(garmin_source, "_client", None), \
                patch.object(garmin_source, "_login", side_effect=AssertionError("no login")):
            self.assertEqual(garmin_source.display_name(), "Alex")


if __name__ == "__main__":
    unittest.main()
