"""Nudges: plain copy, start-time aware, and able to look back.

No network: Garmin reads are replaced, the plan lives in a throwaway database.
"""
from __future__ import annotations

import datetime
import pathlib
import re
import tempfile
import threading
import unittest
from unittest.mock import patch

from app import db, nudges

D = datetime.date
THURSDAY = D(2026, 8, 20)
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")


def _iso(offset: int = 0) -> str:
    return (THURSDAY + datetime.timedelta(days=offset)).isoformat()


def _day(date: str, discipline: str, title: str, minutes: int = 45,
         start: str | None = None, intensity: str = "Z2") -> dict:
    rest = discipline == "rest"
    return {"date": date, "week_index": 0, "phase": "base", "discipline": discipline,
            "title": title, "structure": {"main": title}, "duration_min": 0 if rest else minutes,
            "intensity": intensity, "tsb_target": 10, "why": "base", "is_rest": rest,
            "source": "seed", "start_time": start}


def _act(date: str, sport: str) -> dict:
    return {"date": date, "sport": sport, "minutes": 45, "km": 5.0}


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self._old_path, self._old_local = db._DB_PATH, db._local
        self._tmp = tempfile.TemporaryDirectory()
        db._DB_PATH = pathlib.Path(self._tmp.name) / "nudges.db"
        db._local = threading.local()
        self.activities: list[dict] | None = []
        self.readiness: dict = {}

    def tearDown(self) -> None:
        connection = getattr(db._local, "conn", None)
        if connection is not None:
            connection.close()
        db._DB_PATH, db._local = self._old_path, self._old_local
        self._tmp.cleanup()

    def _plan(self, *days: dict) -> None:
        for day in days:
            db.upsert_plan_day(day)

    def _lift(self, date: str, start: str | None = "12:00", minutes: int = 50) -> None:
        conn = db._conn()
        db._write_plan_strength(conn, db._active_profile_id(), {
            "date": date, "slot": "full", "title": "Full body A", "duration_min": minutes,
            "start_time": start, "routine": None}, "2026-08-17T00:00:00")
        conn.commit()

    def _load(self, days: int = 14) -> dict:
        if self.activities is None:
            raise RuntimeError("Garmin is down")
        return {"activities": list(self.activities)}

    def _at(self, hour: int, minute: int = 0, day: datetime.date = THURSDAY):
        now = datetime.datetime(day.year, day.month, day.day, hour, minute)
        return (patch.object(nudges.config, "local_now", return_value=now),
                patch.object(nudges.garmin_source, "get_recent_load", side_effect=self._load),
                patch.object(nudges.garmin_source, "get_readiness",
                             side_effect=lambda: self.readiness))

    def _nudges(self, hour: int, minute: int = 0, day: datetime.date = THURSDAY) -> dict:
        a, b, c = self._at(hour, minute, day)
        with a, b, c:
            return nudges.get_nudges()

    def _kinds(self, hour: int, minute: int = 0, day: datetime.date = THURSDAY) -> list[str]:
        return [n["kind"] for n in self._nudges(hour, minute, day)["nudges"]]

    def _one(self, kind: str, hour: int, minute: int = 0) -> dict:
        return next(n for n in self._nudges(hour, minute)["nudges"] if n["kind"] == kind)


class UnloggedTests(_Case):
    def test_an_evening_swim_is_not_chased_before_it_can_have_finished(self) -> None:
        self._plan(_day(_iso(), "swim", "Swim technique", 45, "19:00"))
        self.assertNotIn("unlogged", self._kinds(17, 30))
        self.assertNotIn("unlogged", self._kinds(20, 10))     # 19:00 + 45 + 30 min to sync
        nudge = self._one("unlogged", 20, 20)
        self.assertEqual(nudge["title"], "Today's swim is not logged yet")
        self.assertIn("Swim technique is still open.", nudge["detail"])

    def test_a_session_with_no_start_time_waits_for_the_evening(self) -> None:
        self._plan(_day(_iso(), "run", "Easy run"))
        self.assertNotIn("unlogged", self._kinds(16, 30))
        self.assertIn("unlogged", self._kinds(17, 5))

    def test_a_recorded_session_is_not_chased(self) -> None:
        self._plan(_day(_iso(), "run", "Easy run", 45, "07:00"))
        self.activities = [_act(_iso(), "run")]
        self.assertNotIn("unlogged", self._kinds(18))

    def test_the_lift_is_covered_too(self) -> None:
        self._plan(_day(_iso(), "run", "Easy run", 45, "07:00"))
        self._lift(_iso())
        self.activities = [_act(_iso(), "run")]
        nudge = self._one("unlogged", 18)
        self.assertEqual(nudge["title"], "Today's lift is not logged yet")

    def test_two_open_sessions_are_named_together(self) -> None:
        self._plan(_day(_iso(), "run", "Easy run", 45, "07:00"))
        self._lift(_iso())
        self.assertEqual(self._one("unlogged", 18)["title"],
                         "Today's run and lift are not logged yet")

    def test_one_recording_ticks_one_planned_session(self) -> None:
        self._plan(_day(_iso(), "bike", "Trainer ride", 60, "07:00"))
        conn = db._conn()
        db._replace_plan_secondary(conn, db._active_profile_id(), _iso(), [
            {"discipline": "bike", "title": "Commute", "duration_min": 20,
             "start_time": "15:00"}], "2026-08-17T00:00:00")
        conn.commit()
        self.activities = [_act(_iso(), "bike")]
        self.assertEqual(self._one("unlogged", 18)["title"], "Today's bike is not logged yet")

    def test_a_rest_day_has_nothing_open(self) -> None:
        self._plan(_day(_iso(), "rest", "Rest"))
        self.assertNotIn("unlogged", self._kinds(19))

    def test_an_unreachable_garmin_is_unknown_not_a_missed_day(self) -> None:
        self._plan(_day(_iso(), "run", "Easy run", 45, "07:00"),
                   _day(_iso(-1), "swim", "Swim technique", 45, "07:00"))
        self.activities = None
        self.assertEqual(self._kinds(18), [])
        self.assertEqual(self._kinds(8), [])


class LookBackTests(_Case):
    def test_a_skipped_swim_is_said_the_next_morning(self) -> None:
        friday = THURSDAY + datetime.timedelta(days=2)       # a Saturday: no swim tally
        self._plan(_day((friday - datetime.timedelta(days=1)).isoformat(), "swim",
                        "Swim endurance", 50, "07:00"))
        nudge = next(n for n in self._nudges(8, 0, friday)["nudges"]
                     if n["kind"] == "missed_yesterday")
        self.assertEqual(nudge["title"], "Yesterday's swim was missed")
        self.assertIn("Swims are the sessions to protect.", nudge["detail"])
        self.assertEqual(nudge["priority"], "med")

    def test_a_swim_done_that_morning_or_a_day_early_counts(self) -> None:
        saturday = THURSDAY + datetime.timedelta(days=2)
        friday = (saturday - datetime.timedelta(days=1)).isoformat()
        self._plan(_day(friday, "swim", "Swim endurance", 50, "07:00"))
        for done in (saturday.isoformat(), _iso(0)):
            self.activities = [_act(done, "swim")]
            self.assertNotIn("missed_yesterday", self._kinds(8, 0, saturday), done)

    def test_a_missed_key_session_is_named(self) -> None:
        saturday = THURSDAY + datetime.timedelta(days=2)
        friday = (saturday - datetime.timedelta(days=1)).isoformat()
        self._plan(_day(friday, "bike", "Long ride", 150, "08:00"))
        nudge = next(n for n in self._nudges(8, 0, saturday)["nudges"]
                     if n["kind"] == "missed_yesterday")
        self.assertEqual(nudge["title"], "Yesterday's bike was missed")
        self.assertIn("Long ride is a key session.", nudge["detail"])

    def test_a_skipped_easy_run_is_let_go(self) -> None:
        self._plan(_day(_iso(-1), "run", "Easy run", 40, "07:00"))
        self.assertNotIn("missed_yesterday", self._kinds(8))

    def test_it_is_a_morning_nudge_only(self) -> None:
        saturday = THURSDAY + datetime.timedelta(days=2)
        friday = (saturday - datetime.timedelta(days=1)).isoformat()
        self._plan(_day(friday, "swim", "Swim endurance", 50, "07:00"))
        self.assertNotIn("missed_yesterday", self._kinds(14, 0, saturday))
        self.assertNotIn("missed_yesterday", self._kinds(5, 30, saturday))

    def test_thursday_says_how_many_swims_are_done(self) -> None:
        self._plan(_day(_iso(-3), "swim", "Swim technique", 50, "07:00"),
                   _day(_iso(-1), "swim", "Swim CSS", 55, "07:00"),
                   _day(_iso(1), "swim", "Swim endurance", 50, "07:00"))
        self.activities = [_act(_iso(-3), "swim")]
        nudges_now = self._nudges(10)["nudges"]
        swim = next(n for n in nudges_now if n["kind"] == "swim_count")
        self.assertEqual(swim["title"], "1 of 3 swims done this week")
        self.assertIn("weakest leg", swim["detail"])
        # One nudge per problem: yesterday's swim is not also listed on its own.
        self.assertNotIn("missed_yesterday", [n["kind"] for n in nudges_now])

    def test_a_week_on_track_says_nothing(self) -> None:
        self._plan(_day(_iso(-3), "swim", "Swim technique", 50, "07:00"),
                   _day(_iso(-1), "swim", "Swim CSS", 55, "07:00"),
                   _day(_iso(1), "swim", "Swim endurance", 50, "07:00"))
        self.activities = [_act(_iso(-3), "swim"), _act(_iso(-1), "swim")]
        self.assertNotIn("swim_count", self._kinds(10))

    def test_week_swims_counts_planned_due_and_done(self) -> None:
        self._plan(_day(_iso(-3), "swim", "Swim technique"), _day(_iso(-1), "swim", "Swim CSS"),
                   _day(_iso(1), "swim", "Swim endurance"))
        tally = nudges.week_swims(THURSDAY, [_act(_iso(-3), "swim"), _act(_iso(-8), "swim")])
        self.assertEqual(tally, {"planned": 3, "due": 2, "done": 1})
        self.assertIsNone(nudges.week_swims(THURSDAY, None))


class NightlyTests(_Case):
    def test_it_shows_only_on_a_day_with_something_to_review(self) -> None:
        self._plan(_day(_iso(), "rest", "Rest"))
        self.assertNotIn("nightly", self._kinds(21))
        self.activities = [_act(_iso(), "run")]
        self.assertIn("nightly", self._kinds(21))
        self.assertNotIn("nightly", self._kinds(20, 15))

    def test_an_open_session_is_something_to_review(self) -> None:
        self._plan(_day(_iso(), "swim", "Swim technique", 45, "07:00"))
        self.assertIn("nightly", self._kinds(21))

    def test_it_stops_once_the_review_is_written(self) -> None:
        self.activities = [_act(_iso(), "run")]
        self.assertIn("nightly", self._kinds(21))
        db.set_meta(nudges.nightly_meta_key(), _iso())
        self.assertNotIn("nightly", self._kinds(21))
        # Yesterday's marker does not silence tonight.
        db.set_meta(nudges.nightly_meta_key(), _iso(-1))
        self.assertIn("nightly", self._kinds(21))

    def test_the_review_signature_changes_once_in_the_evening(self) -> None:
        self._plan(_day(_iso(), "swim", "Swim technique", 45, "07:00"))
        a, b, c = self._at(21)
        with a, b, c:
            before = nudges.day_review_signature(
                datetime.datetime(2026, 8, 20, 19, 0))
            first = nudges.day_review_signature()
            second = nudges.day_review_signature(datetime.datetime(2026, 8, 20, 22, 30))
            state = nudges.review_state()
        self.assertIsNone(before)
        self.assertEqual(first, "2026-08-20|done:0|open:main:swim")
        self.assertEqual(first, second)
        self.assertEqual([s["discipline"] for s in state["open_sessions"]], ["swim"])

    def test_a_quiet_rest_day_has_no_signature(self) -> None:
        self._plan(_day(_iso(), "rest", "Rest"))
        a, b, c = self._at(21)
        with a, b, c:
            self.assertIsNone(nudges.day_review_signature())

    def test_a_failure_inside_is_no_signature(self) -> None:
        with patch.object(nudges, "review_state", side_effect=RuntimeError("x")):
            self.assertIsNone(nudges.day_review_signature())


class CopyTests(_Case):
    def test_every_nudge_is_plain_text_with_an_empty_icon(self) -> None:
        self._plan(_day(_iso(), "swim", "Swim technique", 45, "07:00"),
                   _day(_iso(-1), "swim", "Swim CSS", 55, "07:00"),
                   _day(_iso(-3), "swim", "Swim technique", 50, "07:00"),
                   _day(_iso(1), "brick", "Race sim brick", 150, "08:00"))
        self.readiness = {"training_readiness": {"score": 31}, "hrv": {"status": "LOW"},
                          "sleep": {"hours": 5.2}}
        seen: dict[str, dict] = {}
        for hour in (8, 13, 18, 21):
            payload = self._nudges(hour)
            self.assertEqual(payload["date"], "2026-08-20")
            self.assertRegex(payload["local_time"], r"^\d\d:\d\d$")
            for nudge in payload["nudges"]:
                seen[nudge["kind"]] = nudge
        self.assertTrue({"fuel_tomorrow", "low_recovery", "sleep_debt", "unlogged",
                         "swim_count", "nightly"} <= set(seen), set(seen))
        for nudge in seen.values():
            self.assertEqual(set(nudge), {"id", "kind", "icon", "title", "detail", "priority"})
            self.assertEqual(nudge["icon"], "")
            self.assertEqual(nudge["id"], nudge["kind"])
            self.assertIn(nudge["priority"], {"high", "med", "low"})
            for text in (nudge["title"], nudge["detail"]):
                self.assertNotIn("—", text)
                self.assertNotIn("–", text)
                self.assertIsNone(_EMOJI.search(text), text)
        self.assertEqual(seen["fuel_tomorrow"]["title"], "Big brick tomorrow. Carb up tonight.")
        self.assertEqual(seen["low_recovery"]["title"], "Recovery is low. Keep today easy.")

    def test_high_priority_comes_first(self) -> None:
        self._plan(_day(_iso(), "swim", "Swim technique", 45, "07:00"),
                   _day(_iso(1), "brick", "Race sim brick", 150, "08:00"))
        priorities = [n["priority"] for n in self._nudges(21)["nudges"]]
        order = {"high": 0, "med": 1, "low": 2}
        self.assertEqual(priorities, sorted(priorities, key=order.get))
        self.assertEqual(priorities[0], "high")

    def test_no_nudge_text_mentions_the_shoulder(self) -> None:
        source = pathlib.Path(nudges.__file__).read_text()
        self.assertNotIn("shoulder", source.lower())


if __name__ == "__main__":
    unittest.main()
