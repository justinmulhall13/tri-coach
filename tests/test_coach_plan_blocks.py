"""Plan blocks in a coach reply: every one is applied, none costs the answer.

Pins the fixes for the block-handling defects found in review:
- a rest day given a session stops being a rest day, and the reverse
- a second adjustment block, or one beside a weekplan, is no longer dropped
- a week row that says nothing about the day's lift leaves the lift alone
- one unusable block never throws the whole answer away
- a change that did not save is said in plain words
"""
from __future__ import annotations

import datetime
import json
import pathlib
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app import coach, config, db, main

_TODAY = datetime.date(2026, 8, 17)          # a Monday


def _msg(text: str) -> SimpleNamespace:
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)],
                           model="test-model", stop_reason="end_turn")


def _day(date: str, title: str, discipline: str = "run", start: str | None = "07:00",
         **extra) -> dict:
    rest = discipline == "rest"
    return {"date": date, "week_index": 0, "phase": "build", "discipline": discipline,
            "title": title, "structure": {"warmup": "10 easy", "main": title, "cooldown": "5 easy"},
            "duration_min": 0 if rest else 45, "intensity": "rest" if rest else "Z2",
            "tsb_target": 10, "why": "base", "is_rest": rest, "source": "seed",
            "start_time": None if rest else start, **extra}


def _block(kind: str, payload) -> str:
    return f"```{kind}\n{json.dumps(payload)}\n```"


class _PlanCase(unittest.TestCase):
    def setUp(self) -> None:
        clock = patch.object(config, "local_today", return_value=_TODAY)
        clock.start()
        self.addCleanup(clock.stop)
        self._old_path, self._old_local = db._DB_PATH, db._local
        self._tmp = tempfile.TemporaryDirectory()
        db._DB_PATH = pathlib.Path(self._tmp.name) / "blocks.db"
        db._local = threading.local()
        for date, title, discipline in (
                ("2026-08-17", "Easy run", "run"), ("2026-08-18", "Threshold run", "run"),
                ("2026-08-19", "Easy swim", "swim"), ("2026-08-20", "Rest", "rest"),
                ("2026-08-21", "Endurance ride", "bike")):
            db.upsert_plan_day(_day(date, title, discipline))
        sync = patch.object(main, "_bg_sync")
        sync.start()
        self.addCleanup(sync.stop)

    def tearDown(self) -> None:
        connection = getattr(db._local, "conn", None)
        if connection is not None:
            connection.close()
        db._DB_PATH, db._local = self._old_path, self._old_local
        self._tmp.cleanup()

    def _lift(self, date: str, **extra) -> None:
        conn = db._conn()
        db._write_plan_strength(conn, db._active_profile_id(), {
            "date": date, "slot": "upper", "title": "Upper A", "duration_min": 50,
            "start_time": "18:00",
            "routine": {"exercises": [{"name": "Lat pulldown", "sets": 3}]},
            "hevy_routine_id": "hevy-123", **extra}, "2026-08-17T00:00:00")
        conn.commit()

    def _extra(self, date: str) -> None:
        conn = db._conn()
        db._replace_plan_secondary(conn, db._active_profile_id(), date, [
            {"discipline": "bike", "title": "Commute", "duration_min": 20,
             "start_time": "08:15"}], "2026-08-17T00:00:00")
        conn.commit()


class RestFlagTests(_PlanCase):
    def test_a_rest_day_given_a_swim_stops_being_a_rest_day(self) -> None:
        coach.accept_adjustment({
            "date": "2026-08-20", "title": "Easy swim", "discipline": "swim",
            "duration_min": 40, "intensity": "easy", "start_time": "06:30",
            "structure": {"warmup": "200 easy", "main": "1200 steady", "cooldown": "100 easy"}})
        day = db.get_plan_day("2026-08-20")
        self.assertFalse(day["is_rest"])
        self.assertEqual((day["discipline"], day["duration_min"], day["start_time"]),
                         ("swim", 40, "06:30"))

    def test_a_session_turned_into_rest_loses_its_time_length_and_blocks(self) -> None:
        coach.accept_adjustment({"date": "2026-08-18", "title": "Rest", "discipline": "rest"})
        day = db.get_plan_day("2026-08-18")
        self.assertTrue(day["is_rest"])
        self.assertEqual(day["duration_min"], 0)
        self.assertIsNone(day["start_time"])
        self.assertEqual(day["structure"]["main"], "Full rest")
        self.assertEqual(day["intensity"], "rest")

    def test_a_block_without_a_form_target_keeps_the_stored_one(self) -> None:
        db.edit_plan_day("2026-08-18", {"tsb_target": 12}, source="seed", record_history=False)
        coach.accept_adjustment({"date": "2026-08-18", "title": "Easy run", "discipline": "run",
                                 "duration_min": 30})
        self.assertEqual(db.get_plan_day("2026-08-18")["tsb_target"], 12)

    def test_a_week_row_without_the_rest_flag_takes_it_from_the_discipline(self) -> None:
        rows = coach._normalize_generated_weekplan([
            {"date": "2026-08-18", "discipline": "rest"},
            {"date": "2026-08-19", "discipline": "swim"},
            {"date": "2026-08-20", "discipline": "run", "is_rest": 0}])
        self.assertEqual([row["is_rest"] for row in rows], [1, 0, 0])


class SeveralBlocksTests(_PlanCase):
    def _swap(self) -> tuple[dict, dict]:
        tuesday = {"date": "2026-08-18", "title": "Easy swim", "discipline": "swim",
                   "duration_min": 45, "intensity": "Z2",
                   "structure": {"warmup": "200 easy", "main": "1500 steady", "cooldown": "100"}}
        wednesday = {"date": "2026-08-19", "title": "Threshold run", "discipline": "run",
                     "duration_min": 50, "intensity": "threshold",
                     "structure": {"warmup": "15 easy", "main": "3x8 min", "cooldown": "10 easy"}}
        return tuesday, wednesday

    def test_two_adjustment_blocks_both_apply_and_undo_together(self) -> None:
        tuesday, wednesday = self._swap()
        result = coach._finish_chat("Swap Tuesday and Wednesday", "2026-08-17", _msg(
            "Swapped.\n" + _block("adjustment", tuesday) + "\n" + _block("adjustment", wednesday)))
        applied = result["applied_change"]
        self.assertTrue(applied["ok"])
        self.assertEqual(applied["kind"], "week")
        self.assertEqual([d["date"] for d in applied["days"]], ["2026-08-18", "2026-08-19"])
        self.assertEqual(db.get_plan_day("2026-08-18")["title"], "Easy swim")
        self.assertEqual(db.get_plan_day("2026-08-19")["title"], "Threshold run")
        # Fields the blocks did not give come from the stored day.
        self.assertEqual(db.get_plan_day("2026-08-19")["why"], "base")
        self.assertEqual(db.get_plan_day("2026-08-19")["start_time"], "07:00")
        self.assertNotIn("adjustment", result["reply"])

        main.plan_undo({"history_ids": applied["undo_ids"]})
        self.assertEqual(db.get_plan_day("2026-08-18")["title"], "Threshold run")
        self.assertEqual(db.get_plan_day("2026-08-19")["title"], "Easy swim")

    def test_the_same_block_written_twice_is_one_change(self) -> None:
        tuesday, _ = self._swap()
        result = coach._finish_chat("Make Tuesday a swim", "2026-08-17", _msg(
            "Done.\n" + _block("adjustment", tuesday) + "\n" + _block("adjustment", tuesday)))
        self.assertTrue(result["applied_change"]["ok"])
        self.assertEqual(db.get_plan_day("2026-08-18")["title"], "Easy swim")

    def test_two_different_blocks_for_one_date_change_nothing(self) -> None:
        tuesday, _ = self._swap()
        other = {**tuesday, "title": "Long ride", "discipline": "bike"}
        result = coach._finish_chat("Change Tuesday", "2026-08-17", _msg(
            "Tuesday is sorted.\n" + _block("adjustment", tuesday) + "\n"
            + _block("adjustment", other)))
        self.assertFalse(result["applied_change"]["ok"])
        self.assertEqual(db.get_plan_day("2026-08-18")["title"], "Threshold run")
        self.assertIn("Tuesday is sorted.", result["reply"])
        self.assertIn("That change did not save", result["reply"])
        self.assertIn("same day twice", result["reply"])
        self.assertIsNone(result["proposed_adjustment"])
        self.assertIsNone(result["proposed_week"])

    def test_an_adjustment_beside_a_weekplan_is_applied_with_it(self) -> None:
        tuesday, wednesday = self._swap()
        week = [{**wednesday, "tsb_target": 10, "is_rest": 0, "why": "Moved from Tuesday."}]
        result = coach._finish_chat("Swap them", "2026-08-17", _msg(
            "Swapped.\n" + _block("weekplan", week) + "\n" + _block("adjustment", tuesday)))
        self.assertTrue(result["applied_change"]["ok"])
        self.assertEqual(db.get_plan_day("2026-08-18")["title"], "Easy swim")
        self.assertEqual(db.get_plan_day("2026-08-19")["title"], "Threshold run")

    def test_the_weekplan_row_wins_when_both_name_a_date(self) -> None:
        _, wednesday = self._swap()
        week = [{**wednesday, "tsb_target": 10, "is_rest": 0, "why": "Moved."}]
        stray = {"date": "2026-08-19", "title": "Something else", "discipline": "bike"}
        merged = coach._merge_plan_blocks([stray], week)
        self.assertEqual([row["title"] for row in merged], ["Threshold run"])

    def test_extract_adjustments_reads_every_block_in_order(self) -> None:
        tuesday, wednesday = self._swap()
        text = _block("adjustment", tuesday) + "\ntext\n```adjustment\nnot json\n```\n" \
            + _block("adjustment", wednesday)
        self.assertEqual([a["date"] for a in coach._extract_adjustments(text)],
                         ["2026-08-18", "2026-08-19"])

    def test_a_merged_rest_day_does_not_keep_the_old_session(self) -> None:
        tuesday, _ = self._swap()
        rest = {"date": "2026-08-19", "title": "Rest", "discipline": "rest"}
        result = coach._finish_chat("Swim Tuesday, rest Wednesday", "2026-08-17", _msg(
            "Done.\n" + _block("adjustment", tuesday) + "\n" + _block("adjustment", rest)))
        self.assertTrue(result["applied_change"]["ok"], result["applied_change"])
        wednesday = db.get_plan_day("2026-08-19")
        self.assertTrue(wednesday["is_rest"])
        self.assertEqual(wednesday["duration_min"], 0)
        self.assertIsNone(wednesday["start_time"])
        self.assertEqual(wednesday["structure"]["main"], "Full rest")


class SameDaySessionsTests(_PlanCase):
    def _week_row(self, **extra) -> dict:
        return {"date": "2026-08-19", "title": "Easy swim", "discipline": "swim",
                "duration_min": 45, "intensity": "Z2", "tsb_target": 10, "is_rest": 0,
                "why": "Moved earlier.", "start_time": "06:00",
                "structure": {"warmup": "200 easy", "main": "1500 steady", "cooldown": "100"},
                **extra}

    def test_a_week_row_that_omits_the_key_keeps_the_lift_and_the_extras(self) -> None:
        self._lift("2026-08-19")
        self._extra("2026-08-19")
        result = coach._finish_chat("Move Wednesday's swim to 6am", "2026-08-17", _msg(
            "Moved.\n" + _block("weekplan", [self._week_row()])))
        self.assertTrue(result["applied_change"]["ok"])
        self.assertEqual(db.get_plan_day("2026-08-19")["start_time"], "06:00")
        lift = db.get_plan_strength("2026-08-19")
        self.assertEqual((lift["title"], lift["slot"], lift["start_time"], lift["duration_min"]),
                         ("Upper A", "upper", "18:00", 50))
        self.assertEqual(lift["routine"]["exercises"][0]["name"], "Lat pulldown")
        self.assertEqual(lift["hevy_routine_id"], "hevy-123")
        extras = db.get_plan_secondary("2026-08-19")
        self.assertEqual([(s["title"], s["start_time"]) for s in extras],
                         [("Commute", "08:15")])

    def test_an_explicit_empty_list_still_clears_them(self) -> None:
        self._lift("2026-08-19")
        self._extra("2026-08-19")
        coach._finish_chat("Clear Wednesday down to the swim", "2026-08-17", _msg(
            "Cleared.\n" + _block("weekplan", [self._week_row(secondary_sessions=[])])))
        self.assertIsNone(db.get_plan_strength("2026-08-19"))
        self.assertEqual(db.get_plan_secondary("2026-08-19"), [])

    def test_a_null_key_is_treated_as_left_out(self) -> None:
        self._lift("2026-08-19")
        _days, lifts, extras = coach._weekplan_for_activation(
            [self._week_row(secondary_sessions=None)])
        self.assertEqual([lift["title"] for lift in lifts], ["Upper A"])
        self.assertEqual(extras, [])

    def test_a_day_whose_main_session_becomes_a_lift_drops_the_stored_lift(self) -> None:
        self._lift("2026-08-19")
        row = self._week_row(title="Upper A", discipline="strength")
        _days, lifts, _extras = coach._weekplan_for_activation([row])
        self.assertEqual(lifts, [])

    def test_a_lift_moved_by_title_keeps_its_exercises_and_hevy_link(self) -> None:
        self._lift("2026-08-19")
        moved = {"discipline": "strength", "title": "Upper A", "duration_min": 50,
                 "intensity": "moderate", "why": "Moved to Friday.", "start_time": "17:00",
                 "structure": {"main": "As written in Hevy"}}
        coach.accept_adjustment({"date": "2026-08-21", "title": "Endurance ride",
                                 "discipline": "bike", "secondary_sessions": [moved]})
        friday = db.get_plan_strength("2026-08-21")
        self.assertEqual(friday["routine"]["exercises"][0]["name"], "Lat pulldown")
        self.assertEqual(friday["hevy_routine_id"], "hevy-123")
        self.assertEqual((friday["slot"], friday["start_time"]), ("upper", "17:00"))

    def test_a_week_placeholder_block_is_filled_from_the_moved_session(self) -> None:
        db.edit_plan_day("2026-08-19", {"structure": {
            "warmup": "300 easy + 4x50 build", "main": "1500 continuous steady",
            "cooldown": "100 easy backstroke"}}, source="seed", record_history=False)
        row = {"date": "2026-08-21", "title": "Easy swim", "discipline": "swim",
               "duration_min": 45, "intensity": "Z2", "tsb_target": 10, "is_rest": 0,
               "why": "Moved to Friday.",
               "structure": {"warmup": "same as planned", "main": "Same set as planned",
                             "cooldown": "200 easy"}}
        prepared = coach._prepare_generated_week([row])
        self.assertEqual(prepared[0]["structure"], {
            "warmup": "300 easy + 4x50 build", "main": "1500 continuous steady",
            "cooldown": "200 easy"})

    def test_the_coach_sees_the_lift_and_the_extras_on_each_day(self) -> None:
        self._lift("2026-08-19")
        self._extra("2026-08-19")
        rows = coach._plan_rows(db.get_plan("2026-08-17", "2026-08-21"),
                                "2026-08-17", "2026-08-21")
        wednesday = next(row for row in rows if row["date"] == "2026-08-19")
        self.assertEqual(wednesday["lift"]["title"], "Upper A")
        self.assertEqual(wednesday["lift"]["exercise_count"], 1)
        self.assertEqual(wednesday["extra_sessions"][0]["title"], "Commute")
        self.assertEqual(wednesday["start_time"], "07:00")
        self.assertEqual(wednesday["structure"]["main"], "Easy swim")
        self.assertEqual(next(r for r in rows if r["date"] == "2026-08-20")["is_rest"], 1)


class ReplySurvivesBadBlocksTests(_PlanCase):
    def test_a_comparison_sign_no_longer_rejects_the_change(self) -> None:
        adjustment = {"date": "2026-08-18", "title": "Easy run", "discipline": "run",
                      "duration_min": 40, "intensity": "Z2, HR <140",
                      "structure": {"warmup": "", "main": "40 min, HR<=140", "cooldown": ""}}
        result = coach._finish_chat("Make tomorrow easy", "2026-08-17",
                                    _msg("Easy tomorrow.\n" + _block("adjustment", adjustment)))
        self.assertTrue(result["applied_change"]["ok"])
        day = db.get_plan_day("2026-08-18")
        self.assertEqual(day["intensity"], "Z2, HR under 140")
        self.assertEqual(day["structure"]["main"], "40 min, HR at most 140")

    def test_real_markup_still_never_reaches_storage(self) -> None:
        adjustment = {"date": "2026-08-18", "title": "<script>alert(1)</script>",
                      "discipline": "run", "duration_min": 40}
        coach._finish_chat("Make tomorrow easy", "2026-08-17",
                           _msg("Ok.\n" + _block("adjustment", adjustment)))
        title = db.get_plan_day("2026-08-18")["title"]
        self.assertNotIn("<", title)
        self.assertNotIn(">", title)
        # The strict boundary for API clients is unchanged.
        with self.assertRaises(coach.AdjustmentValidationError):
            coach.accept_adjustment(adjustment)

    def test_a_past_date_keeps_the_answer_and_says_it_did_not_save(self) -> None:
        adjustment = {"date": "2026-08-10", "title": "Long run", "discipline": "run"}
        result = coach._finish_chat("I did my long run last week", "2026-08-17",
                                    _msg("Nice work on that.\n" + _block("adjustment", adjustment)))
        self.assertFalse(result["applied_change"]["ok"])
        self.assertIn("Nice work on that.", result["reply"])
        self.assertIn("That change did not save: that day has already passed. "
                      "Nothing in the plan moved.", result["reply"])
        self.assertNotIn("Done", result["reply"])
        self.assertNotIn("Validation", result["reply"])
        # History carries the same truth, so the next turn does not believe it moved.
        self.assertIn("did not save", db.get_chat(limit=5)[-1]["content"])
        # The validator would refuse the manual card too, so none is offered.
        self.assertIsNone(result["proposed_adjustment"])

    def test_a_block_only_reply_that_fails_never_says_done(self) -> None:
        adjustment = {"date": "2026-08-10", "title": "Long run", "discipline": "run"}
        result = coach._finish_chat("Move it", "2026-08-17", _msg(_block("adjustment", adjustment)))
        self.assertTrue(result["reply"].startswith("That change did not save"))

    def test_a_failure_that_is_not_a_validation_error_keeps_the_manual_card(self) -> None:
        adjustment = {"date": "2026-08-18", "title": "Easy run", "discipline": "run"}
        with patch.object(coach.db, "edit_plan_day", side_effect=RuntimeError("disk full")):
            result = coach._finish_chat("Make tomorrow easy", "2026-08-17",
                                        _msg("Easy.\n" + _block("adjustment", adjustment)))
        self.assertFalse(result["applied_change"]["ok"])
        self.assertEqual(result["proposed_adjustment"]["title"], "Easy run")
        self.assertIn("did not save", result["reply"])
        self.assertNotIn("disk full", result["reply"])
        self.assertNotIn("RuntimeError", result["reply"])

    def test_the_sources_line_stays_last_after_a_failure(self) -> None:
        adjustment = {"date": "2026-08-10", "title": "Long run", "discipline": "run"}
        citation = SimpleNamespace(title="Race site", url="https://example.test/race")
        message = SimpleNamespace(content=[SimpleNamespace(
            type="text", text="Checked it.\n" + _block("adjustment", adjustment),
            citations=[citation])], model="test-model", stop_reason="end_turn")
        result = coach._finish_chat("Look up the race and move my run", "2026-08-17", message)
        self.assertTrue(result["reply"].endswith("[Race site](https://example.test/race)"))
        stored = db.get_chat(limit=5)[-1]["content"]
        self.assertNotIn("https://example.test/race", stored)
        self.assertIn("did not save", stored)

    def test_an_invalid_week_still_raises_nothing_and_writes_nothing(self) -> None:
        week = [{"date": "2026-08-18", "title": "Run once feet normal", "discipline": "run",
                 "duration_min": 30, "intensity": "easy", "tsb_target": 10, "is_rest": 0,
                 "why": "Wait for the feet.", "structure": {"main": "30 easy"}}]
        result = coach._finish_chat("Plan it", "2026-08-17",
                                    _msg("Here is the week.\n" + _block("weekplan", week)))
        self.assertFalse(result["applied_change"]["ok"])
        self.assertIsNone(result["plan_id"])
        self.assertEqual(db.get_plan_day("2026-08-18")["title"], "Threshold run")
        self.assertIn("cannot wait on how an injury feels", result["reply"])

    def test_a_draft_that_cannot_be_stored_still_raises(self) -> None:
        week = [{"date": "2026-08-18", "title": "Easy run", "discipline": "run",
                 "duration_min": 30, "intensity": "easy", "tsb_target": 10, "is_rest": 0,
                 "why": "Easy day.", "structure": {"main": "30 easy"}}]
        with patch.object(coach.db, "create_plan_draft", side_effect=RuntimeError("locked")), \
                patch.object(coach.db, "add_chat") as add_chat:
            with self.assertRaises(coach.PlanDraftPersistenceError):
                coach._finish_chat("Plan it", "2026-08-17",
                                   _msg("Week.\n" + _block("weekplan", week)))
        add_chat.assert_not_called()


class ScheduleFactTests(_PlanCase):
    def _reply(self, items) -> SimpleNamespace:
        return _msg("Sounds like a good weekend. Tuesday is the key run.\n"
                    + _block("schedule_constraints", items))

    def test_a_range_that_already_ended_is_history_and_is_dropped_quietly(self) -> None:
        past = {"kind": "travel", "label": "Away", "start_date": "2026-08-14",
                "end_date": "2026-08-16"}
        result = coach._finish_chat("I was away all weekend", "2026-08-17", self._reply([past]))
        self.assertIn("Tuesday is the key run.", result["reply"])
        self.assertNotIn("did not save", result["reply"])
        self.assertEqual(result["saved_schedule_constraints"], [])
        self.assertIsNone(result.get("schedule_constraints_error"))

    def test_one_unusable_item_does_not_cost_the_usable_one(self) -> None:
        facts, rejected = coach._schedule_constraints_from_reply(_block("schedule_constraints", [
            {"kind": "nonsense"},
            {"kind": "travel", "label": "Away", "start_date": "2026-08-22",
             "end_date": "2026-08-23"}]))
        self.assertEqual(rejected, 1)
        self.assertEqual([fact["label"] for fact in facts], ["Away"])

    def test_no_block_is_none_and_broken_json_is_counted(self) -> None:
        self.assertEqual(coach._schedule_constraints_from_reply("plain text"), (None, 0))
        self.assertEqual(coach._schedule_constraints_from_reply(
            "```schedule_constraints\n[not json]\n```"), ([], 1))

    def test_an_unusable_fact_keeps_the_answer(self) -> None:
        result = coach._finish_chat("I have a thing next week", "2026-08-17",
                                    self._reply([{"kind": "nonsense"}]))
        self.assertIn("Tuesday is the key run.", result["reply"])
        self.assertFalse(result["schedule_constraints_saved"])


class ConditionalLanguageTests(unittest.TestCase):
    def test_gating_a_session_on_an_injury_state_is_still_refused(self) -> None:
        for text in ("Run once feet normal.", "Once feet feel normal, not on a fixed day.",
                     "Long run when you are cleared by the physio",
                     "Start running again once the Achilles is pain-free",
                     "Ride until the calf is fully recovered"):
            self.assertTrue(coach._CONDITIONAL_SCHEDULE_RE.search(text), text)

    def test_ordinary_coaching_sentences_pass(self) -> None:
        for text in ("Easy spin after Saturday's long ride leaves the legs sore.",
                     "3x10 min @ HR 142-152; if HR drifts above 152 ease back to normal Z2",
                     "Ride instead of run when legs are sore (his rule).",
                     "If your legs are still sore Thursday, ride instead of running.",
                     "Next rep when HR is back to normal",
                     "Keep it easy if you feel better than expected"):
            self.assertIsNone(coach._CONDITIONAL_SCHEDULE_RE.search(text), text)

    def test_a_match_never_spans_two_fields_of_one_row(self) -> None:
        prose = json.dumps({"title": "Run when fresh", "why": "Shins fine this week"})
        self.assertIsNone(coach._CONDITIONAL_SCHEDULE_RE.search(prose))

    def test_only_real_gating_lines_are_removed_from_the_visible_reply(self) -> None:
        text = ("Week set.\n- Run: once feet feel normal, not on a fixed day.\n"
                "- Bike: easy spin after Saturday's ride leaves the legs sore.")
        cleaned = coach._fixed_week_visible_reply(text)
        self.assertNotIn("feet feel normal", cleaned)
        self.assertIn("legs sore", cleaned)


if __name__ == "__main__":
    unittest.main()
