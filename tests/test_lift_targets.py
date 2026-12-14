from __future__ import annotations

import datetime
import json
import pathlib
import tempfile
import threading
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import db, lift_targets as lt, lifting_split, routes_lifting
from app import strength_weights as sw


TODAY = datetime.date(2026, 12, 14)          # a Monday


def _set(lb: float | None, reps: int | None, kind: str = "normal", **extra) -> dict:
    item: dict = {"type": kind, **extra}
    if lb is not None:
        item["weight_kg"] = sw.lb_to_kg(lb)
    if reps is not None:
        item["reps"] = reps
    return item


def _workout(date: str, exercises: list, *, time: str = "18:00:00Z",
             title: str = "Full Body A") -> dict:
    return {"id": f"w-{date}", "start_time": f"{date}T{time}", "title": title,
            "exercises": [{"exercise_template_id": tid, "title": name, "sets": sets}
                          for tid, name, sets in exercises]}


def _seed_line(day: dict, sets: int = 3) -> str:
    return "; ".join(f"{e['title']} — {min(e['sets'], sets)}×{e['reps']}"
                     for e in day["exercises"])


def _lift(date: str = "2026-12-14", *, level: str = "heavy", day_index: int = 0,
          **extra) -> dict:
    day = lifting_split.DEFAULT_SPLIT[day_index]
    return {"date": date, "slot": "full", "title": day["name"], "routine": None,
            "duration_min": 50, "effort_level": level,
            "effort_cue": "Strength phase: work up to heavy sets, 2 reps in reserve.",
            "structure": {"main": _seed_line(day)}, "source": "seed", **extra}


def _planned(title: str = "Front Squat", sets: int = 3, reps: str = "5-6", **extra) -> dict:
    return lt._planned(title, sets, reps, **extra)


def _target(sets: list, *, planned: dict | None = None, earlier: list | None = None,
            date: str = "2026-12-07", allow: bool = True, today: datetime.date = TODAY) -> dict:
    log = [_workout(date, [("FS", "Front Squat (Barbell)", sets)])]
    for index, older in enumerate(earlier or []):
        log.append(_workout(f"2026-11-{20 - index:02d}", [("FS", "Front Squat (Barbell)", older)]))
    history = lt.index_history(log)
    planned = planned or _planned()
    return lt.target_for(planned, lt.match_history(planned, history),
                         today=today, allow_progress=allow)


class RepLabelTests(unittest.TestCase):
    def test_a_range_gives_its_top(self) -> None:
        self.assertEqual(lt.parse_reps("8-10 each leg"),
                         {"low": 8, "high": 10, "timed": False})

    def test_a_single_number_is_both_ends(self) -> None:
        self.assertEqual(lt.parse_reps("3"), {"low": 3, "high": 3, "timed": False})

    def test_a_hold_has_no_rep_target(self) -> None:
        parsed = lt.parse_reps("30-40 s each side")
        self.assertTrue(parsed["timed"])
        self.assertIsNone(parsed["high"])

    def test_junk_is_not_a_rep_target(self) -> None:
        for label in ("", None, "as many as possible", "0"):
            self.assertIsNone(lt.parse_reps(label)["high"], label)


class PlannedExerciseTests(unittest.TestCase):
    def test_the_seeded_line_is_read_with_its_phase_dose(self) -> None:
        day = lifting_split.DEFAULT_SPLIT[0]
        lift = {"title": day["name"], "structure": {"main": _seed_line(day, sets=2)}}
        planned = lt.planned_exercises(lift, lifting_split.DEFAULT_SPLIT)
        self.assertEqual([p["title"] for p in planned], [e["title"] for e in day["exercises"]])
        # The calendar shows two sets in a recovery week, so the tab does too.
        self.assertTrue(all(p["sets"] == 2 for p in planned))
        self.assertEqual(planned[0]["reps"], "5-6")
        self.assertEqual(planned[0]["rep_high"], 6)
        self.assertEqual(planned[0]["rest_seconds"], 150)

    def test_an_exercise_dropped_from_the_seeded_line_stays_dropped(self) -> None:
        day = lifting_split.DEFAULT_SPLIT[2]
        kept = [e for e in day["exercises"] if "jump" not in e["title"].lower()]
        lift = {"title": day["name"], "structure": {"main": "; ".join(
            f"{e['title']} — 2×{e['reps']}" for e in kept)}}
        titles = [p["title"] for p in lt.planned_exercises(lift, lifting_split.DEFAULT_SPLIT)]
        self.assertNotIn("Trap Bar Jump", titles)
        self.assertEqual(len(titles), 5)

    def test_an_unreadable_line_falls_back_to_the_split_day(self) -> None:
        lift = {"title": "Full Body B", "structure": {"main": "the usual, then some core"}}
        planned = lt.planned_exercises(lift, lifting_split.DEFAULT_SPLIT)
        self.assertEqual(planned[0]["title"], "Bulgarian Split Squat")
        self.assertEqual(len(planned), 6)

    def test_a_stored_routine_wins_and_is_named_from_template_titles(self) -> None:
        lift = {"title": "Full Body A", "structure": {"main": "Front Squat — 3×5-6"},
                "routine": {"title": "Custom", "exercises": [
                    {"exercise_template_id": "T1", "rest_seconds": 90, "sets": [
                        {"type": "warmup", "reps": 10},
                        {"type": "normal", "rep_range": {"start": 8, "end": 10}},
                        {"type": "normal", "rep_range": {"start": 8, "end": 10}}]},
                    {"exercise_template_id": "T2", "sets": [
                        {"type": "normal", "duration_seconds": 40}]}]}}
        planned = lt.planned_exercises(lift, lifting_split.DEFAULT_SPLIT,
                                       {"T1": "Hack Squat (Machine)", "T2": "Side Plank"})
        self.assertEqual([p["title"] for p in planned], ["Hack Squat (Machine)", "Side Plank"])
        self.assertEqual(planned[0]["sets"], 2)          # the warm-up is not a working set
        self.assertEqual(planned[0]["reps"], "8-10")
        self.assertEqual(planned[0]["exercise_template_id"], "T1")
        self.assertTrue(planned[1]["timed"])

    def test_nothing_planned_is_an_empty_list_not_a_crash(self) -> None:
        for lift in (None, {}, {"title": "Mystery", "structure": {}}, "x", 3):
            self.assertEqual(lt.planned_exercises(lift, lifting_split.DEFAULT_SPLIT), [])


class HistoryMatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.history = lt.index_history([
            _workout("2026-12-07", [("IBD", "Incline Bench Press (Dumbbell)", [_set(50, 8)]),
                                    ("BSS", "Bulgarian Split Squat", [_set(40, 8)])]),
            _workout("2026-11-30", [("IBD", "Incline Bench Press (Dumbbell)", [_set(45, 8)])]),
            _workout("2026-11-23", [("IBB", "Incline Bench Press (Barbell)", [_set(135, 5)])]),
        ])

    def test_a_template_id_is_matched_directly(self) -> None:
        entry = lt.match_history(_planned("Anything", template_id="IBB"), self.history)
        self.assertEqual(entry["title"], "Incline Bench Press (Barbell)")

    def test_the_equipment_variant_he_uses_most_wins(self) -> None:
        entry = lt.match_history(_planned("Incline Bench Press"), self.history)
        self.assertEqual(entry["title"], "Incline Bench Press (Dumbbell)")

    def test_a_plan_that_names_its_equipment_is_not_answered_from_another(self) -> None:
        # He presses dumbbells most weeks. A barbell day still reads the barbell log.
        barbell = lt.match_history(_planned("Incline Bench Press (Barbell)"), self.history)
        self.assertEqual(barbell["title"], "Incline Bench Press (Barbell)")
        # No machine press has ever been logged, so there is no number to borrow.
        self.assertIsNone(lt.match_history(_planned("Incline Bench Press (Machine)"),
                                           self.history))
        target = lt.target_for(_planned("Incline Bench Press (Machine)", 3, "6-8"), None,
                               today=TODAY)
        self.assertEqual((target["target_basis"], target["target_weight_lb"]),
                         ("no_history", None))
        # A log with no equipment in its title still answers a plan that has one.
        plain = lt.index_history([_workout("2026-12-07", [("HT", "Hip Thrust", [_set(185, 8)])])])
        self.assertEqual(lt.match_history(_planned("Hip Thrust (Barbell)"), plain)["title"],
                         "Hip Thrust")

    def test_a_different_movement_sharing_a_word_is_not_borrowed(self) -> None:
        # "Squat" must not take its weight from a Bulgarian split squat.
        self.assertIsNone(lt.match_history(_planned("Squat"), self.history))
        self.assertIsNone(lt.match_history(_planned("Bench Press"), self.history))

    def test_dates_follow_the_athletes_zone_not_utc(self) -> None:
        log = [_workout("2026-12-08", [("FS", "Front Squat", [_set(135, 5)])],
                        time="03:30:00Z")]
        local = lt.index_history(log, tz=ZoneInfo("America/Vancouver"))
        self.assertEqual(local["FS"]["sessions"][0]["date"], "2026-12-07")
        self.assertEqual(lt.index_history(log)["FS"]["sessions"][0]["date"], "2026-12-08")

    def test_hostile_history_is_ignored(self) -> None:
        for junk in (None, "x", 3, [None, 3, {"start_time": "nope"},
                                   {"start_time": "2026-12-01T10:00:00Z", "exercises": "x"},
                                   {"start_time": "2026-12-01T10:00:00Z",
                                    "exercises": [{"title": "A", "sets": [None, {"reps": True}]}]}]):
            self.assertEqual({k: v for k, v in lt.index_history(junk).items()
                              if v["sessions"]}, {})


class TargetRuleTests(unittest.TestCase):
    def test_every_set_at_the_top_of_the_range_adds_one_increment(self) -> None:
        target = _target([_set(135, 6), _set(135, 6), _set(135, 6)])
        self.assertEqual(target["target_basis"], "progress")
        self.assertEqual(target["target_weight_lb"], 140.0)
        self.assertEqual(target["increment_lb"], 5.0)
        self.assertEqual(target["target_label"], "140 lb")
        self.assertEqual(target["last_session"]["label"], "135 x 6, 135 x 6, 135 x 6")
        self.assertEqual(target["last_session"]["days_ago"], 7)

    def test_one_set_short_of_the_top_holds(self) -> None:
        target = _target([_set(135, 6), _set(135, 6), _set(135, 5)])
        self.assertEqual(target["target_basis"], "hold")
        self.assertEqual(target["target_reason"], "not_top_of_range")
        self.assertEqual(target["target_weight_lb"], 135.0)
        self.assertEqual(target["provenance"]["weight_provenance"], "hevy_history")

    def test_a_held_weight_is_the_heaviest_working_set_not_a_back_off(self) -> None:
        target = _target([_set(135, 5), _set(125, 6), _set(125, 6)])
        self.assertEqual(target["target_weight_lb"], 135.0)
        self.assertEqual(target["target_basis"], "hold")

    def test_warm_ups_do_not_decide_the_rule_but_do_show_the_increment(self) -> None:
        target = _target([_set(45, 10, "warmup"), _set(95, 3, "warmup"),
                          _set(135, 6), _set(135, 6), _set(135, 6)])
        self.assertEqual(target["target_basis"], "progress")
        self.assertEqual(target["target_weight_lb"], 140.0)
        self.assertEqual(target["last_session"]["label"], "135 x 6, 135 x 6, 135 x 6")

    def test_a_day_that_is_not_heavy_holds_even_at_the_top(self) -> None:
        target = _target([_set(135, 6)] * 3, allow=False)
        self.assertEqual((target["target_basis"], target["target_reason"]),
                         ("hold", "plan_holds_load"))
        self.assertEqual(target["target_weight_lb"], 135.0)

    def test_old_history_is_held_and_flagged(self) -> None:
        target = _target([_set(135, 6)] * 3, date="2026-11-01")
        self.assertEqual(target["target_reason"], "stale_history")
        self.assertTrue(target["stale"])
        self.assertEqual(target["target_weight_lb"], 135.0)
        self.assertIn("43 days ago", target["note"])

    def test_fewer_sets_than_planned_is_not_enough_to_move_up(self) -> None:
        target = _target([_set(135, 6), _set(135, 6)])
        self.assertEqual(target["target_reason"], "fewer_sets")
        self.assertEqual(target["target_weight_lb"], 135.0)

    def test_a_big_jump_is_held_rather_than_prescribed(self) -> None:
        # One logged 50 lb set is "explained" by a 10 lb step. 60 lb is a 20% jump.
        target = _target([_set(50, 6)] * 3)
        self.assertEqual(target["target_reason"], "step_too_large")
        self.assertEqual(target["target_weight_lb"], 50.0)

    def test_a_small_plate_step_is_allowed_on_a_light_weight(self) -> None:
        target = _target([_set(20, 6)] * 3, earlier=[[_set(17.5, 6)]])
        self.assertEqual(target["target_basis"], "progress")
        self.assertEqual(target["target_weight_lb"], 22.5)
        self.assertEqual(target["target_label"], "22.5 lb")
        # 12.5% is outside the write boundary's 105% band, so it is display only.
        self.assertFalse(target["provenance"]["hevy_writable"])
        self.assertIsNone(target["provenance"]["derivation"])

    def test_an_odd_selector_stack_steps_to_a_weight_it_has_produced(self) -> None:
        target = _target([_set(192, 6)] * 3, earlier=[[_set(202, 3)], [_set(332, 1)]])
        self.assertEqual(target["target_basis"], "progress")
        self.assertEqual(target["target_weight_lb"], 202.0)
        self.assertEqual(target["provenance"]["weight_provenance"], "hevy_history")

    def test_an_odd_stack_with_nothing_close_above_holds(self) -> None:
        target = _target([_set(192, 6)] * 3, earlier=[[_set(332, 1)]])
        self.assertEqual(target["target_basis"], "hold")
        self.assertEqual(target["target_weight_lb"], 192.0)

    def test_no_history_gives_no_number(self) -> None:
        target = lt.target_for(_planned(), None, today=TODAY)
        self.assertIsNone(target["target_weight_lb"])
        self.assertEqual(target["target_basis"], "no_history")
        self.assertEqual(target["target_label"], "Set in Hevy")
        self.assertIsNone(target["last_session"])
        self.assertIsNone(target["increment_lb"])

    def test_a_bodyweight_exercise_gets_no_invented_weight(self) -> None:
        target = _target([_set(None, 10), _set(None, 10)])
        self.assertIsNone(target["target_weight_lb"])
        self.assertEqual(target["target_label"], "Bodyweight")
        self.assertEqual(target["load"], "bodyweight")
        self.assertEqual(target["last_session"]["label"], "10 reps, 10 reps")

    def test_a_timed_hold_is_labelled_timed(self) -> None:
        target = _target([_set(None, None, duration_seconds=40)] * 2,
                         planned=_planned("Front Squat", 3, "30-40 s each side"))
        self.assertIsNone(target["target_weight_lb"])
        self.assertEqual(target["target_label"], "Timed")
        self.assertEqual(target["last_session"]["label"], "40 s, 40 s")

    def test_a_weighted_exercise_with_a_timed_plan_never_progresses(self) -> None:
        target = _target([_set(25, 10)] * 3, planned=_planned("Front Squat", 3, "40 s"))
        self.assertEqual((target["target_basis"], target["target_reason"]),
                         ("hold", "no_rep_target"))

    def test_only_the_most_recent_session_decides(self) -> None:
        target = _target([_set(140, 4), _set(140, 4), _set(140, 4)],
                         earlier=[[_set(135, 6)] * 3])
        self.assertEqual(target["target_basis"], "hold")
        self.assertEqual(target["target_weight_lb"], 140.0)

    def test_targets_are_clean_pounds(self) -> None:
        # Hevy stores 135 lb as 61.235042773811365 kg. Nothing shown is that.
        target = _target([_set(135, 6)] * 3)
        shown = [target["target_weight_lb"], target["increment_lb"],
                 target["provenance"]["anchor"]["weight_lb"],
                 *[s["weight_lb"] for s in target["last_session"]["sets"]]]
        self.assertEqual(shown, [140.0, 5.0, 135.0, 135.0, 135.0, 135.0])
        for text in (target["target_label"], target["note"], target["last_session"]["label"],
                     target["provenance"]["explanation"]):
            self.assertNotIn("61.2", text)
            self.assertNotIn("kg", text)


class ProvenanceTests(unittest.TestCase):
    def test_a_progression_inside_the_band_passes_the_write_boundary_check(self) -> None:
        target = _target([_set(135, 6)] * 3)
        provenance = target["provenance"]
        self.assertEqual(provenance["weight_provenance"], "hevy_derived")
        self.assertTrue(provenance["hevy_writable"])
        anchor_kg = provenance["anchor"]["weight_kg"]
        history = {("FS", round(anchor_kg, 4)): {"reps": 6, "date": "2026-12-07"}}
        self.assertIsNone(sw.verify_derivation(
            provenance["derivation"], history, claimed_weight_kg=provenance["weight_kg"]))

    def test_a_held_weight_is_the_exact_stored_value(self) -> None:
        target = _target([_set(135, 5)] * 3)
        self.assertEqual(target["provenance"]["weight_kg"], sw.lb_to_kg(135))
        self.assertEqual(target["provenance"]["anchor"],
                         {"weight_lb": 135.0, "weight_kg": sw.lb_to_kg(135), "reps": 5,
                          "date": "2026-12-07"})

    def test_a_weight_written_into_the_planned_routine_stands(self) -> None:
        planned = _planned("Front Squat", 3, "5-6", template_id="FS",
                           routine_weight_kg=sw.lb_to_kg(115),
                           routine_provenance="hevy_derived",
                           routine_derivation={"exercise_template_id": "FS", "pct": 0.85})
        target = _target([_set(135, 6)] * 3, planned=planned)
        self.assertEqual(target["target_weight_lb"], 115.0)
        self.assertEqual((target["target_basis"], target["target_reason"]),
                         ("hold", "routine_weight"))
        self.assertEqual(target["last_session"]["label"], "135 x 6, 135 x 6, 135 x 6")

    def test_a_routine_weight_without_provenance_is_not_trusted(self) -> None:
        lift = {"title": "X", "routine": {"exercises": [{"exercise_template_id": "FS", "sets": [
            {"type": "normal", "reps": 5, "weight_kg": 100.0}]}]}}
        planned = lt.planned_exercises(lift, [], {"FS": "Front Squat"})
        self.assertIsNone(planned[0]["routine_weight_kg"])


class TodayPayloadTests(unittest.TestCase):
    LOG = [_workout("2026-12-07", [
        ("FS", "Front Squat (Barbell)", [_set(135, 6), _set(135, 6), _set(135, 6)]),
        ("LP", "Lat Pulldown (Cable)", [_set(120, 10), _set(120, 9), _set(120, 8)]),
        ("DB", "Dead Bug", [_set(None, 10), _set(None, 10), _set(None, 10)]),
    ])]

    def _build(self, **overrides) -> dict:
        args = {"today": TODAY, "lifts": [_lift()], "workouts": self.LOG,
                "split_days": list(lifting_split.DEFAULT_SPLIT)}
        args.update(overrides)
        return lt.build_today(**args)

    def test_todays_lift_lists_each_exercise_with_a_target(self) -> None:
        payload = self._build()
        self.assertTrue(payload["has_lift"])
        self.assertTrue(payload["is_today"])
        self.assertEqual(payload["unit"], "lb")
        lift = payload["lift"]
        self.assertEqual((lift["title"], lift["date"], lift["days_until"]),
                         ("Full Body A", "2026-12-14", 0))
        self.assertEqual(lift["split_slot"], "full_a")
        by_title = {e["title"]: e for e in lift["exercises"]}
        self.assertEqual(len(by_title), 6)
        squat = by_title["Front Squat"]
        self.assertEqual((squat["sets"], squat["reps"], squat["reps_label"]), (3, "5-6", "5-6"))
        self.assertEqual((squat["target_weight_lb"], squat["target_basis"]), (140.0, "progress"))
        self.assertEqual(squat["matched_title"], "Front Squat (Barbell)")
        self.assertEqual(by_title["Lat Pulldown"]["target_basis"], "hold")
        self.assertEqual(by_title["Lat Pulldown"]["target_weight_lb"], 120.0)
        self.assertEqual(by_title["Romanian Deadlift"]["target_basis"], "no_history")
        self.assertIsNone(by_title["Romanian Deadlift"]["target_weight_lb"])
        self.assertEqual(by_title["Dead Bug"]["target_label"], "Bodyweight")

    def test_every_exercise_carries_the_documented_fields(self) -> None:
        for exercise in self._build()["lift"]["exercises"]:
            for field in ("title", "sets", "reps", "reps_label", "target_weight_lb",
                          "target_basis", "target_reason", "target_label", "note",
                          "last_session", "increment_lb", "provenance", "load", "stale",
                          "rest_seconds", "rep_high", "matched_title"):
                self.assertIn(field, exercise, field)
            self.assertIn(exercise["target_basis"], ("progress", "hold", "no_history"))

    def test_the_next_lift_is_returned_when_today_has_none(self) -> None:
        payload = self._build(lifts=[_lift("2026-12-18", day_index=2), _lift("2026-12-16", day_index=1)])
        self.assertTrue(payload["has_lift"])
        self.assertFalse(payload["is_today"])
        self.assertEqual(payload["lift"]["date"], "2026-12-16")
        self.assertEqual(payload["lift"]["days_until"], 2)
        self.assertEqual(payload["lift"]["weekday"], "Wednesday")
        self.assertEqual(payload["lift"]["title"], "Full Body B")

    def test_a_past_lift_is_never_offered(self) -> None:
        payload = self._build(lifts=[_lift("2026-12-11")])
        self.assertFalse(payload["has_lift"])
        self.assertIsNone(payload["lift"])

    def test_no_planned_lift_is_a_clean_empty_answer(self) -> None:
        for lifts in ([], None, "x", [None, {"date": "nope"}]):
            payload = self._build(lifts=lifts)
            self.assertFalse(payload["has_lift"])
            self.assertIsNone(payload["lift"])
            self.assertEqual(payload["date"], "2026-12-14")

    def test_a_moderate_day_holds_every_weight(self) -> None:
        payload = self._build(lifts=[_lift(level="moderate")])
        self.assertFalse(payload["lift"]["progression_allowed"])
        bases = {e["target_basis"] for e in payload["lift"]["exercises"]}
        self.assertNotIn("progress", bases)

    def test_nothing_on_the_tab_mentions_the_shoulder(self) -> None:
        for index in range(3):
            day = lifting_split.DEFAULT_SPLIT[index]
            lift = _lift(day_index=index, why=day["why"],
                         effort_cue="Easy today, the shoulder needs it.")
            payload = self._build(lifts=[lift])
            self.assertNotIn("shoulder", json.dumps(payload).lower(), day["name"])
            self.assertIsNone(payload["lift"]["effort_cue"])
        self.assertEqual(self._build()["lift"]["effort_cue"],
                         "Strength phase: work up to heavy sets, 2 reps in reserve.")

    def test_display_copy_is_plain(self) -> None:
        payload = self._build()
        for exercise in payload["lift"]["exercises"]:
            for field in ("note", "target_label"):
                self.assertNotIn("—", exercise[field])
                self.assertNotIn("kg", exercise[field])

    def test_hevy_down_still_shows_the_plan_without_numbers(self) -> None:
        payload = self._build(workouts=[], hevy_connected=False,
                              hevy_reason="HEVY_API_KEY is not configured")
        self.assertTrue(payload["has_lift"])
        self.assertFalse(payload["hevy"]["connected"])
        self.assertEqual(payload["hevy"]["reason"], "HEVY_API_KEY is not configured")
        for exercise in payload["lift"]["exercises"]:
            self.assertIsNone(exercise["target_weight_lb"])
            self.assertEqual(exercise["target_basis"], "no_history")
            # It does not claim nothing was logged when it simply could not look.
            self.assertEqual(exercise["target_reason"], "hevy_unavailable")
            self.assertEqual(exercise["note"], "Hevy could not be read. Set the weight in Hevy.")
        connected = self._build(workouts=[])["lift"]["exercises"][0]
        self.assertEqual((connected["target_reason"], connected["note"]),
                         ("no_history", "No weight logged yet. Set it in Hevy."))

    def test_a_workout_logged_today_marks_the_lift_done(self) -> None:
        # 19:00 in Vancouver on the 14th is 03:00 UTC on the 15th.
        log = self.LOG + [_workout("2026-12-15", [("FS", "Front Squat (Barbell)",
                                                   [_set(140, 6)])], time="03:00:00Z")]
        payload = self._build(workouts=log, tz=ZoneInfo("America/Vancouver"))
        self.assertTrue(payload["lift"]["completed"])
        self.assertEqual(payload["hevy"]["logged_today"]["date"], "2026-12-14")
        self.assertFalse(self._build()["lift"]["completed"])

    def test_todays_own_session_is_not_its_own_evidence(self) -> None:
        # He lifted 140 today. The card still shows what today's target was,
        # worked out from last week, not next week's number.
        log = self.LOG + [_workout("2026-12-14", [
            ("FS", "Front Squat (Barbell)", [_set(140, 6), _set(140, 6), _set(140, 6)])])]
        payload = self._build(workouts=log)
        squat = payload["lift"]["exercises"][0]
        self.assertTrue(payload["lift"]["completed"])
        self.assertEqual(squat["target_weight_lb"], 140.0)
        self.assertEqual(squat["last_session"]["date"], "2026-12-07")
        self.assertEqual(payload["hevy"]["last_logged"], "2026-12-14")

    def test_the_payload_is_json(self) -> None:
        json.dumps(self._build())


class RouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old_path, self._old_local = db._DB_PATH, db._local
        self._tmp = tempfile.TemporaryDirectory()
        db._DB_PATH = pathlib.Path(self._tmp.name) / "lift.db"
        db._local = threading.local()
        app = FastAPI()
        app.include_router(routes_lifting.router)
        self.client = TestClient(app)
        self._patches = [
            patch.object(routes_lifting.config, "local_today", return_value=TODAY),
            patch.object(routes_lifting.hevy_connector, "status",
                         return_value={"connected": True}),
            patch.object(routes_lifting.hevy_connector, "all_workouts",
                         return_value=TodayPayloadTests.LOG),
            patch.object(routes_lifting.hevy_connector, "catalog_names", return_value=({}, {})),
            patch.object(routes_lifting.hevy_connector, "known_exercises",
                         return_value=({}, {})),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()
        conn = getattr(db._local, "conn", None)
        if conn is not None:
            conn.close()
        db._DB_PATH, db._local = self._old_path, self._old_local
        self._tmp.cleanup()

    def test_the_route_serves_todays_stored_lift(self) -> None:
        db.upsert_plan_strength(_lift())
        response = self.client.get("/api/lifting/today")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        payload = response.json()
        self.assertTrue(payload["is_today"])
        self.assertEqual(payload["lift"]["title"], "Full Body A")
        self.assertEqual(payload["lift"]["exercises"][0]["target_weight_lb"], 140.0)
        self.assertIsNone(payload["plan_error"])

    def test_the_route_finds_the_next_lift(self) -> None:
        db.upsert_plan_strength(_lift("2026-12-16", day_index=1))
        payload = self.client.get("/api/lifting/today").json()
        self.assertFalse(payload["is_today"])
        self.assertEqual(payload["lift"]["date"], "2026-12-16")

    def test_an_empty_calendar_answers_200(self) -> None:
        response = self.client.get("/api/lifting/today")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["has_lift"])

    def test_a_hevy_failure_does_not_fail_the_route(self) -> None:
        db.upsert_plan_strength(_lift())
        with patch.object(routes_lifting.hevy_connector, "status",
                          side_effect=RuntimeError("boom")):
            response = self.client.get("/api/lifting/today")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload["hevy"]["connected"])
        self.assertEqual(len(payload["lift"]["exercises"]), 6)
        self.assertIsNone(payload["lift"]["exercises"][0]["target_weight_lb"])

    def test_a_routine_exercise_nobody_has_logged_is_named_from_the_catalogue(self) -> None:
        routine = {"title": "Custom", "exercises": [
            {"exercise_template_id": "FS", "sets": [{"type": "normal", "reps": 5}]},
            {"exercise_template_id": "NEW1", "sets": [{"type": "normal", "reps": 8}]}]}
        db.upsert_plan_strength({**_lift(), "title": "Custom", "routine": routine,
                                 "source": "coach"})

        class _Catalogue:
            calls = 0

            def all_exercise_templates(self) -> list:
                _Catalogue.calls += 1
                return [{"id": "NEW1", "title": "Copenhagen Plank"}, {"id": "ZZ"}, None]

        with patch.object(routes_lifting.hevy_connector, "connector",
                          return_value=_Catalogue()):
            payload = self.client.get("/api/lifting/today").json()
        self.assertEqual([e["title"] for e in payload["lift"]["exercises"]],
                         ["Front Squat (Barbell)", "Copenhagen Plank"])
        self.assertEqual(_Catalogue.calls, 1)
        self.assertEqual(payload["lift"]["exercises"][0]["target_weight_lb"], 140.0)

    def test_a_seeded_lift_never_reads_the_catalogue(self) -> None:
        db.upsert_plan_strength(_lift())
        with patch.object(routes_lifting.hevy_connector, "connector",
                          side_effect=AssertionError("catalogue read")):
            self.assertEqual(self.client.get("/api/lifting/today").status_code, 200)

    def test_a_stored_split_edit_reaches_the_split_slot(self) -> None:
        days = [dict(d, exercises=list(d["exercises"])) for d in lifting_split.DEFAULT_SPLIT]
        days[0]["name"] = "Monday Heavy"
        db.save_lifting_split(days)
        db.upsert_plan_strength({**_lift(), "title": "Monday Heavy"})
        payload = self.client.get("/api/lifting/today").json()
        self.assertEqual(payload["lift"]["split_slot"], "full_a")


if __name__ == "__main__":
    unittest.main()
