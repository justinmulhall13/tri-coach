"""The coach sees plan adherence, readiness and goal arithmetic every turn.

Adherence comes from `app.compliance`, which is another module's work, so every
read of it is defensive: a missing module, an old signature or any exception
means "no adherence block this turn", never a failed chat. Whether misses add
up to a pattern, and whether it has already been said, is decided in code.
"""
from __future__ import annotations

import datetime
import json
import pathlib
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import app
from app import coach, config, db, hevy_connector

D = datetime.date
_TODAY = D(2026, 12, 10)                      # a Thursday


def _summary(**extra) -> dict:
    base = {
        "window": {"start": "2026-11-09", "end": "2026-12-10", "full_weeks": 4},
        "sessions": {"planned": 14, "done": 10, "missed": 4},
        "sessions_by_sport": {"swim": {"planned": 5, "done": 2},
                              "run": {"planned": 5, "done": 4}},
        "missed_key_sessions": [
            {"date": "2026-12-02", "sport": "swim", "title": "Swim technique"},
            {"date": "2026-11-29", "sport": "run", "title": "Long run"},
            {"date": "2026-11-25", "sport": "swim", "title": "Swim CSS"},
            {"date": "2026-11-18", "sport": "swim", "title": "Swim technique"},
        ],
        "missed_key_by_sport": {"swim": 3, "run": 1},
        "longest_gap_days": 2,
    }
    return {**base, **extra}


class PatternTests(unittest.TestCase):
    def test_repeated_misses_of_one_sport_are_a_pattern_with_the_sessions_named(self) -> None:
        pattern = coach._adherence_pattern(_summary())
        self.assertTrue(pattern["raise_now"])
        self.assertEqual([entry["sport"] for entry in pattern["missed"]], ["swim"])
        swim = pattern["missed"][0]
        self.assertEqual(swim["missed"], 3)
        self.assertEqual((swim["planned"], swim["done"]), (5, 2))
        self.assertEqual([(s["date"], s["weekday"], s["title"]) for s in swim["sessions"]], [
            ("2026-11-18", "Wednesday", "Swim technique"),
            ("2026-11-25", "Wednesday", "Swim CSS"),
            ("2026-12-02", "Wednesday", "Swim technique")])
        self.assertEqual(pattern["marks"],
                         ["2026-11-18:swim", "2026-11-25:swim", "2026-12-02:swim"])

    def test_one_missed_session_is_a_slip_not_a_pattern(self) -> None:
        single = _summary(missed_key_sessions=[
            {"date": "2026-12-02", "sport": "swim", "title": "Swim technique"}],
            missed_key_by_sport={"swim": 1})
        self.assertIsNone(coach._adherence_pattern(single))
        self.assertIsNone(coach._adherence_pattern({}))

    def test_swims_are_listed_before_any_other_sport(self) -> None:
        both = _summary(missed_key_sessions=[
            {"date": "2026-12-01", "sport": "bike", "title": "Long ride"},
            {"date": "2026-11-24", "sport": "bike", "title": "Long ride"},
            {"date": "2026-12-02", "sport": "swim", "title": "Swim"},
            {"date": "2026-11-25", "sport": "swim", "title": "Swim"}],
            missed_key_by_sport={"bike": 2, "swim": 2})
        pattern = coach._adherence_pattern(both)
        self.assertEqual([entry["sport"] for entry in pattern["missed"]], ["swim", "bike"])

    def test_a_pattern_already_named_is_not_raised_again(self) -> None:
        named = {"2026-11-18:swim", "2026-11-25:swim", "2026-12-02:swim"}
        pattern = coach._adherence_pattern(_summary(), named)
        self.assertFalse(pattern["raise_now"])
        self.assertTrue(all(not session["new"] for session in pattern["missed"][0]["sessions"]))

    def test_a_new_miss_on_top_of_a_named_pattern_is_raised(self) -> None:
        named = {"2026-11-18:swim", "2026-11-25:swim"}
        pattern = coach._adherence_pattern(_summary(), named)
        self.assertTrue(pattern["raise_now"])
        self.assertEqual([session["new"] for session in pattern["missed"][0]["sessions"]],
                         [False, False, True])

    def test_a_run_of_empty_days_counts_only_when_sessions_went_missing(self) -> None:
        quiet = _summary(missed_key_sessions=[], missed_key_by_sport={}, longest_gap_days=6)
        pattern = coach._adherence_pattern(quiet)
        self.assertEqual(pattern["gap_days"], 6)
        self.assertEqual(pattern["marks"], ["gap:6"])
        self.assertEqual(pattern["missed"], [])
        planned_break = _summary(missed_key_sessions=[], missed_key_by_sport={},
                                 longest_gap_days=6,
                                 sessions={"planned": 3, "done": 3, "missed": 0})
        self.assertIsNone(coach._adherence_pattern(planned_break))

    def test_odd_shapes_from_an_older_module_do_not_raise(self) -> None:
        odd = {"missed_key_sessions": ["x", {"date": None}, {"sport": "swim"}],
               "missed_key_by_sport": "nope", "sessions": [], "longest_gap_days": True}
        self.assertIsNone(coach._adherence_pattern(odd))


class _MetaCase(unittest.TestCase):
    def setUp(self) -> None:
        clock = patch.object(config, "local_today", return_value=_TODAY)
        clock.start()
        self.addCleanup(clock.stop)
        self._old_path, self._old_local = db._DB_PATH, db._local
        self._tmp = tempfile.TemporaryDirectory()
        db._DB_PATH = pathlib.Path(self._tmp.name) / "adherence.db"
        db._local = threading.local()
        coach._PATTERN_PENDING["marks"] = None

    def tearDown(self) -> None:
        connection = getattr(db._local, "conn", None)
        if connection is not None:
            connection.close()
        db._DB_PATH, db._local = self._old_path, self._old_local
        self._tmp.cleanup()
        coach._PATTERN_PENDING["marks"] = None

    def _module(self, **attrs):
        """Stand in for `app.compliance` for the length of one test."""
        fake = SimpleNamespace(**attrs)
        return patch.object(app, "compliance", fake, create=True)


class DefensiveReadTests(_MetaCase):
    def test_a_missing_module_means_no_block(self) -> None:
        had = "compliance" in app.__dict__
        saved = app.__dict__.pop("compliance", None)
        try:
            with patch.dict(sys.modules, {"app.compliance": None}):
                self.assertIsNone(coach._plan_adherence({"activities": []}, _TODAY))
        finally:
            if had:
                app.compliance = saved

    def test_an_exception_inside_the_module_means_no_block(self) -> None:
        def boom(*_a, **_k):
            raise RuntimeError("plan table missing")
        with self._module(coach_summary=boom):
            self.assertIsNone(coach._plan_adherence(None, _TODAY))
        with self._module(coach_summary=boom, report=boom, summarise_for_coach=boom):
            self.assertIsNone(coach._plan_adherence({"activities": []}, _TODAY))

    def test_a_module_without_the_function_means_no_block(self) -> None:
        with self._module():
            self.assertIsNone(coach._plan_adherence(None, _TODAY))

    def test_an_unreadable_garmin_never_becomes_missed_sessions(self) -> None:
        called = []
        with self._module(coach_summary=lambda: called.append(1) or _summary()):
            self.assertIsNone(coach._plan_adherence({"error": "GarminDown"}, _TODAY))
        self.assertEqual(called, [])

    def test_nothing_to_report_means_no_block(self) -> None:
        for empty in (None, {}, "text", []):
            with self._module(coach_summary=lambda empty=empty: empty):
                self.assertIsNone(coach._plan_adherence(None, _TODAY))

    def test_the_activity_list_in_hand_is_reused_instead_of_a_second_garmin_read(self) -> None:
        seen: dict = {}

        def report(weeks, today, *, load=None):
            seen.update(weeks=weeks, today=today, load=load)
            return {"raw": True}

        def never():
            raise AssertionError("coach_summary would read Garmin again")

        load = {"activities": [{"date": "2026-12-09", "sport": "run"}]}
        with self._module(report=report, summarise_for_coach=lambda raw: _summary(),
                          coach_summary=never):
            out = coach._plan_adherence(load, _TODAY)
        self.assertEqual(seen, {"weeks": 4, "today": _TODAY, "load": load})
        self.assertEqual(out["sessions"]["missed"], 4)

    def test_an_older_signature_falls_back_to_the_modules_own_summary(self) -> None:
        def report(weeks):                       # no `today`, no `load`
            return {}
        with self._module(report=report, summarise_for_coach=lambda raw: {},
                          coach_summary=lambda: _summary()):
            out = coach._plan_adherence({"activities": []}, _TODAY)
        self.assertEqual(out["sessions"]["planned"], 14)

    def test_the_counts_still_go_out_when_the_pattern_cannot_be_judged(self) -> None:
        with self._module(coach_summary=lambda: _summary()), \
                patch.object(coach, "_adherence_pattern", side_effect=RuntimeError("bug")):
            out = coach._plan_adherence(None, _TODAY)
        self.assertEqual(out["sessions"]["missed"], 4)
        self.assertNotIn("pattern", out)


class NamedOnceTests(_MetaCase):
    def _adherence(self, summary=None):
        with self._module(coach_summary=lambda: summary or _summary()):
            return coach._plan_adherence(None, _TODAY)

    def test_the_pattern_goes_out_without_its_internal_marks(self) -> None:
        out = self._adherence()
        self.assertTrue(out["pattern"]["raise_now"])
        self.assertNotIn("marks", out["pattern"])
        self.assertEqual(out["pattern"]["missed"][0]["sport"], "swim")

    def test_once_the_reply_names_it_the_next_turn_is_told_it_was_said(self) -> None:
        self._adherence()
        self.assertTrue(coach._ack_adherence_pattern(
            "You have missed the last three Wednesday swims: Nov 18, Nov 25, Dec 2."))
        again = self._adherence()
        self.assertFalse(again["pattern"]["raise_now"])
        # Nothing is pending, so a later reply cannot acknowledge anything.
        self.assertFalse(coach._ack_adherence_pattern("You missed a swim."))

    def test_a_reply_that_did_not_get_to_it_leaves_it_to_be_raised(self) -> None:
        self._adherence()
        self.assertFalse(coach._ack_adherence_pattern("No. Twelve days out. Get to bed."))
        self.assertTrue(self._adherence()["pattern"]["raise_now"])

    def test_a_new_miss_is_raised_even_after_the_first_was_named(self) -> None:
        self._adherence()
        coach._ack_adherence_pattern("Three swims skipped.")
        more = _summary()
        more["missed_key_sessions"] = [
            {"date": "2026-12-09", "sport": "swim", "title": "Swim CSS"},
            *more["missed_key_sessions"]]
        out = self._adherence(more)
        self.assertTrue(out["pattern"]["raise_now"])
        self.assertEqual([s["new"] for s in out["pattern"]["missed"][0]["sessions"]],
                         [False, False, False, True])

    def test_the_memory_is_scoped_to_the_event(self) -> None:
        self.assertIn("adherence_pattern_named", coach._pattern_named_key())
        self.assertEqual(coach._pattern_named_key(),
                         coach.coaching_contract.scoped_meta_key("adherence_pattern_named"))

    def test_a_finished_chat_turn_acknowledges_the_pattern(self) -> None:
        self._adherence()
        message = SimpleNamespace(content=[SimpleNamespace(
            type="text", text="You have missed three Wednesday swims. Thursday 6am, booked.")],
            model="test-model", stop_reason="end_turn")
        coach._finish_chat("how is my week", _TODAY.isoformat(), message)
        self.assertFalse(self._adherence()["pattern"]["raise_now"])


class RealModuleTests(_MetaCase):
    """One pass through the real `app.compliance`, with the activity list handed in."""

    def test_three_skipped_wednesday_swims_reach_the_coach_as_a_named_pattern(self) -> None:
        try:
            from app import compliance  # noqa: F401
        except Exception:  # noqa: BLE001
            self.skipTest("app.compliance is not present in this checkout")
        activities = []
        monday = D(2026, 11, 9)
        for week in range(5):
            start = monday + datetime.timedelta(days=7 * week)
            for offset, discipline, title, minutes in (
                    (0, "run", "Easy run", 45), (2, "swim", "Swim technique", 50),
                    (5, "bike", "Long ride", 130)):
                date = (start + datetime.timedelta(days=offset)).isoformat()
                db.upsert_plan_day({
                    "date": date, "week_index": week, "phase": "base",
                    "discipline": discipline, "title": title, "structure": {"main": title},
                    "duration_min": minutes, "intensity": "Z2", "tsb_target": 10,
                    "why": "base", "is_rest": False, "source": "seed", "start_time": "07:00"})
                skipped = discipline == "swim" and week in (1, 2, 3)
                if date < _TODAY.isoformat() and not skipped:
                    activities.append({
                        "date": date, "sport": discipline, "minutes": minutes, "km": 5,
                        "name": title, "activity_id": len(activities) + 1,
                        "start_local": f"{date}T07:00:00"})
        out = coach._plan_adherence({"activities": activities}, _TODAY)
        self.assertIsNotNone(out)
        swim = out["pattern"]["missed"][0]
        self.assertEqual(swim["sport"], "swim")
        self.assertEqual([(s["date"], s["weekday"]) for s in swim["sessions"]], [
            ("2026-11-18", "Wednesday"), ("2026-11-25", "Wednesday"),
            ("2026-12-02", "Wednesday")])
        self.assertTrue(out["pattern"]["raise_now"])
        json.dumps(out)                      # the block must serialise into the context


class ReadinessContextTests(unittest.TestCase):
    V2 = {
        "version": 2, "score": 58, "label": "Building", "limiter": "capability",
        "limiter_note": "The swim is the leg furthest from the goal.",
        "phase": "base", "weeks_out": 30, "missing": ["durability"],
        "components": {
            "adherence": {"has_data": True, "score": 71, "weight": 0.3,
                          "effective_weight": 0.4, "sentence": "10 of 14 sessions done."},
            "capability": {"has_data": True, "score": 44, "weight": 0.3,
                           "sentence": "Swim pace is behind the goal.",
                           "legs": {"swim": {"has_data": True, "current": "2:20/100m",
                                             "gap_pct": 19.5, "swims_counted": 4,
                                             "sentence": "4 swims average 2:20 per 100 m."},
                                    "bike": {"has_data": False,
                                             "sentence": "No ride long enough to judge."}}},
            "fitness": {"has_data": True, "score": 60.123456, "sentence": "CTL is rising."},
            "durability": {"has_data": False, "sentence": "Not enough long sessions yet."},
        },
        "basis": "v2",
    }

    def test_every_part_reaches_the_coach_with_its_score_and_sentence(self) -> None:
        out = coach._readiness_context(self.V2)
        self.assertEqual((out["version"], out["score"], out["limiter"]), (2, 58, "capability"))
        self.assertEqual(set(out["components"]),
                         {"adherence", "capability", "fitness", "durability"})
        self.assertEqual(out["components"]["capability"]["legs"]["swim"]["gap_pct"], 19.5)
        self.assertEqual(out["components"]["fitness"]["score"], 60.12)
        self.assertFalse(out["components"]["durability"]["has_data"])
        self.assertEqual(out["missing"], ["durability"])
        json.dumps(out)

    def test_absent_or_unavailable_readiness_is_no_block(self) -> None:
        for value in (None, {}, {"error": "x"}, {"available": False, "components": {}},
                      {"score": 50}, "text"):
            self.assertIsNone(coach._readiness_context(value), value)

    def test_the_older_shape_still_goes_out(self) -> None:
        old = {"score": 62, "label": "On track", "components": {
            "volume": {"score": 70, "detail": "ok"}, "long_sessions": {"score": 50}}}
        out = coach._readiness_context(old)
        self.assertEqual(out["score"], 62)
        self.assertEqual(set(out["components"]), {"volume", "long_sessions"})

    def test_goal_feasibility_pairs_each_required_pace_with_the_measured_leg(self) -> None:
        required = {"legs": {
            "swim": {"goal_split": "0:37", "distance_km": 1.9,
                     "required_pace_per_100m": "1:56"},
            "bike": {"goal_split": "2:36", "distance_km": 90.0, "required_speed_kmh": 34.6}},
            "provenance": "arithmetic on the self-reported goal split"}
        with patch.object(coach.coaching_contract, "goal_requirements", return_value=required):
            out = coach._goal_feasibility(self.V2)
        self.assertEqual(out["legs"]["swim"]["evidence"]["current"], "2:20/100m")
        self.assertEqual(out["legs"]["swim"]["evidence"]["gap_pct"], 19.5)
        self.assertIsNone(out["legs"]["bike"]["evidence"])
        self.assertEqual(out["legs"]["bike"]["evidence_note"], "No ride long enough to judge.")
        self.assertIn("how_to_use", out)

    def test_no_goal_split_or_a_broken_contract_is_no_block(self) -> None:
        with patch.object(coach.coaching_contract, "goal_requirements", return_value=None):
            self.assertIsNone(coach._goal_feasibility(self.V2))
        with patch.object(coach.coaching_contract, "goal_requirements",
                          side_effect=RuntimeError("profile unreadable")):
            self.assertIsNone(coach._goal_feasibility(self.V2))

    def test_a_swim_row_carries_its_pace_per_100_m(self) -> None:
        swim = coach._with_swim_pace({"sport": "swim", "km": 2.0, "minutes": 46.0})
        self.assertEqual(swim["pace_per_100m"], "2:18")
        self.assertIn("rests included", swim["pace_note"])
        run = {"sport": "run", "km": 10, "minutes": 50}
        self.assertEqual(coach._with_swim_pace(run), run)
        empty = {"sport": "swim", "km": 0, "minutes": 10}
        self.assertEqual(coach._with_swim_pace(empty), empty)


class ContextPayloadTests(unittest.TestCase):
    """The whole context once, with every upstream read replaced."""

    def _payload(self, *, adherence, readiness) -> dict:
        live = {
            "readiness": {}, "load": {"activities": [
                {"date": "2026-08-14", "sport": "swim", "km": 2.0, "minutes": 46.0}],
                "by_sport": {}},
            "long_load": {"activities": []},
            "training_load": {}, "fitness": {}, "pmc": {}, "zones": {},
            "weight": {"kg": 85.4, "as_of": "2026-08-15", "source": "self-reported",
                       "provider": "Garmin"},
        }
        now = datetime.datetime(2026, 8, 15, 9, 0, tzinfo=datetime.timezone.utc)
        previous = hevy_connector.connector()
        hevy_connector.reset()
        self.addCleanup(hevy_connector.configure, previous)
        phase = {"name": "IRONMAN 70.3", "date": "2027-07-11", "days_remaining": 330,
                 "weeks_remaining": 47.1, "phase": "build", "block_phase": "base",
                 "block_phases": ["recovery", "base", "build", "specific", "peak", "taper"],
                 "mode": "TRIATHLON", "distances": {}}
        with (
            patch.object(coach, "_live_context", return_value=live),
            patch.object(coach.config, "local_now", return_value=now),
            patch.object(coach.config, "race_phase", return_value=phase),
            patch.object(coach, "_event_readiness", side_effect=readiness),
            patch.object(coach, "_plan_adherence", return_value=adherence),
            patch.object(coach.suggest, "todays_suggestion", return_value={}),
            patch("app.baselines.get_baselines", return_value={}),
            patch("app.insights.get_insights", return_value={}),
            patch.object(coach.db, "get_plan", return_value=[]),
            patch.object(coach.db, "get_constraints", return_value=[]),
            patch.object(coach.db, "get_constraint_history", return_value=[]),
            patch.object(coach.db, "get_plan_day", return_value=None),
            patch.object(coach, "_strength_load", return_value={"activities": []}),
        ):
            return json.loads(coach._context_block("how am I tracking"))

    def test_adherence_readiness_and_the_block_phase_are_in_the_context(self) -> None:
        adherence = {**_summary(), "pattern": {"raise_now": True, "missed": []}}
        payload = self._payload(adherence=adherence,
                                readiness=lambda **_: ReadinessContextTests.V2)
        self.assertTrue(payload["plan_adherence"]["pattern"]["raise_now"])
        self.assertEqual(payload["event_readiness"]["version"], 2)
        self.assertIn("capability", payload["event_readiness"]["components"])
        self.assertEqual(payload["race"]["phase"], "base")
        self.assertEqual(payload["race"]["countdown_phase"], "build")
        swim = next(a for a in payload["recent_activities"] if a.get("sport") == "swim")
        self.assertEqual(swim["pace_per_100m"], "2:18")

    def test_a_turn_without_either_still_builds(self) -> None:
        def broken(**_):
            raise RuntimeError("readiness module changed")
        payload = self._payload(adherence=None, readiness=broken)
        # Absent, not null: the prompt reads a missing key as "could not be compared".
        self.assertNotIn("plan_adherence", payload)
        self.assertNotIn("event_readiness", payload)
        self.assertIn("race", payload)


if __name__ == "__main__":
    unittest.main()
