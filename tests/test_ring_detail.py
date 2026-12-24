"""The Today rings payload and the detail screens behind each ring.

Everything Garmin or the database would answer is patched, so nothing here
touches the network or the real store.
"""
from __future__ import annotations

import contextlib
import datetime
import json
import unittest
from unittest.mock import patch

from app import (compliance, config, db, event_readiness, garmin_source, ring_detail, rings,
                 suggest)

D = datetime.date
TODAY = D(2026, 12, 14)                    # a Monday
NOW = "2026-12-14T08:00:00"

P703 = {"id": "ironman-70-3-victoria-2027-05-30-test", "event": "IRONMAN 70.3 Victoria",
        "mode": "TRIATHLON", "date": "2027-05-30",
        "disciplines_and_distances": {"swim_km": 1.9, "bike_km": 90.0, "run_km": 21.1},
        "goal": {"target": "5:00", "split": {"swim": "0:37", "bike": "2:36", "run": "1:39"}},
        "pacing_targets": {"run_goal_min_per_km": "4:41", "swim_goal_per_100m": "1:57"}}

STAGES = [
    {"stage": "light", "start": "2026-12-13T22:50:00", "end": "2026-12-13T23:40:00", "minutes": 50.0},
    {"stage": "deep", "start": "2026-12-13T23:40:00", "end": "2026-12-14T00:55:00", "minutes": 75.0},
    {"stage": "awake", "start": "2026-12-14T00:55:00", "end": "2026-12-14T01:05:00", "minutes": 10.0},
    {"stage": "rem", "start": "2026-12-14T01:05:00", "end": "2026-12-14T02:35:00", "minutes": 90.0},
    {"stage": "light", "start": "2026-12-14T02:35:00", "end": "2026-12-14T06:20:00", "minutes": 225.0},
]

# The shape `garmin_source._sleep_summary` returns.
SLEEP = {
    "hours": 7.33, "score": 81, "deep_h": 1.25, "rem_h": 1.5, "light_h": 4.58, "awake_h": 0.17,
    "date": TODAY.isoformat(), "bedtime": "2026-12-13T22:50", "wake_time": "2026-12-14T06:20",
    "time_in_bed_h": 7.5, "efficiency_pct": 98, "awakenings": 1, "need_h": 8.0,
    "pct_of_need": 92, "stages": STAGES, "avg_overnight_hrv_ms": 61.0,
    "derived": ["efficiency_pct", "pct_of_need"],
}

CURRENT = {"is_current": True, "state": "current", "source_date": TODAY.isoformat()}
STALE = {"is_current": False, "state": "stale", "source_date": "2026-12-13"}

HRV_SERIES = [{"date": (TODAY - datetime.timedelta(days=n)).isoformat(), "hrv_ms": value}
              for n, value in zip(range(6, -1, -1), (58, 60, None, 63, 57, 62, 64))]


def _readiness(*, fresh: bool = True, sleep: dict | None = SLEEP) -> dict:
    return {
        "date": TODAY.isoformat(),
        "training_readiness": {"score": 72, "level": "HIGH", "as_of": NOW,
                               "freshness": CURRENT if fresh else STALE},
        "current_readiness": {"score": 55, "level": "MODERATE", "is_post_exercise": True,
                              "freshness": CURRENT},
        "sleep": sleep,
        "hrv": {"last_night_ms": 64, "weekly_ms": 61, "status": "BALANCED",
                "baseline_low_ms": 55, "baseline_high_ms": 70, "series_7d": HRV_SERIES},
        "body_battery": {"current": 80}, "stress": {"avg": 24},
        "resting_hr_bpm": 44, "missing": [],
    }


TRAINING_LOAD = {"acute_load": 620, "chronic_load": 700, "load_ratio": 0.89,
                 "freshness": CURRENT}

WELLNESS = [{"date": (TODAY - datetime.timedelta(days=n)).isoformat(), "hrv_ms": 58 + n % 3,
             "rhr_bpm": 46, "sleep_h": 7.4, "sleep_score": 80, "readiness_score": 70,
             "body_battery": 75, "stress": 26} for n in range(1, 9)]

WEEK = {
    "week_start": "2026-12-14", "week_end": "2026-12-20", "today": "2026-12-14",
    "is_current": True, "phase": "base", "has_plan": True, "activities_ok": True,
    "activities_known_from": None,
    "minutes": {"done": 95, "planned": 609, "pct": 16},
    "sessions": {"done": 2, "missed": 0, "planned": 10, "partial": 0, "upcoming": 8},
    "hours_by_sport": {"swim": {"done_h": 0.8, "planned_h": 2.6},
                       "bike": {"done_h": 0.0, "planned_h": 3.2},
                       "run": {"done_h": 0.0, "planned_h": 2.2},
                       "lift": {"done_h": 0.8, "planned_h": 2.2}},
    "days": [(TODAY + datetime.timedelta(days=n)).isoformat() for n in range(7)],
    "day_labels": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    "by_sport": [
        {"sport": "swim", "cells": ["done", None, "planned", None, "planned", None, None],
         "done_min": 50, "planned_min": 155, "done_h": 0.8, "planned_h": 2.6},
        {"sport": "bike", "cells": [None, "planned", None, None, None, "planned", None],
         "done_min": 0, "planned_min": 190, "done_h": 0.0, "planned_h": 3.2},
        {"sport": "run", "cells": [None, None, None, "planned", None, None, "planned"],
         "done_min": 0, "planned_min": 129, "done_h": 0.0, "planned_h": 2.2},
        {"sport": "lift", "cells": ["done", None, "planned", None, "planned", None, None],
         "done_min": 45, "planned_min": 135, "done_h": 0.8, "planned_h": 2.2},
    ],
    "session_list": [], "missed": [],
}

V2 = {
    "available": True, "version": 2, "score": 74, "label": "Close", "capped_by": None,
    "limiter": "adherence", "event_label": "70.3", "days_left": 167, "phase": "base",
    "weeks_out": 23, "lowest_volume_bucket": None, "coverage": 1.0,
    "limiter_note": "Plan adherence is the limiter. 33 of 40 planned sessions done in the "
                    "last four weeks. Most missed: swims, 7 of 12.",
    "component_order": ["adherence", "durability", "capability", "fitness"],
    "components": {
        "adherence": {"label": "Plan adherence", "score": 58, "weight": 0.3, "has_data": True,
                      "sentence": "33 of 40 planned sessions done in the last four weeks. "
                                  "Most missed: swims, 7 of 12."},
        "durability": {"label": "Durability", "score": 92, "weight": 0.25, "has_data": True,
                       "sentence": "Longest run in six weeks is 10 km."},
        "capability": {"label": "Goal pace", "score": None, "weight": 0.25, "has_data": False,
                       "sentence": "Not enough data yet to compare any leg with its goal pace."},
        "fitness": {"label": "Fitness trend", "score": 80, "weight": 0.2, "has_data": True,
                    "sentence": "Fitness is rising about 8.0 a week."},
    },
    "basis": "Scored against where this block should be today, not against race day.",
}


class _Client:
    """Just enough of the Garmin client for the strain and sleep reads."""

    def __init__(self, *, load_today: float = 300, sleep_raw: dict | None = None) -> None:
        self.load_today = load_today
        self.sleep_raw = sleep_raw or {}

    def get_stats(self, day: str) -> dict:
        return {"vigorousIntensityMinutes": 20, "moderateIntensityMinutes": 10,
                "totalSteps": 9000, "dailyStepGoal": 12000, "activeKilocalories": 500,
                "floorsAscended": 6}

    def get_activities(self, start: int, limit: int) -> list:
        return [{"startTimeLocal": f"{TODAY.isoformat()} 07:00:00",
                 "activityTrainingLoad": self.load_today},
                {"startTimeLocal": "2026-12-13 07:00:00", "activityTrainingLoad": 999}]

    def get_sleep_data(self, day: str) -> dict:
        return self.sleep_raw

    def get_respiration_data(self, day: str) -> dict:
        return {"avgSleepRespirationValue": 14.0}

    def get_activity_hr_in_timezones(self, activity_id) -> list:
        return []


def _world(*, readiness=None, training_load=None, load=None, client=None, wellness=None,
           week=WEEK, event=V2, profile=P703):
    """Patch every outside read the rings and their sheets make."""
    stack = contextlib.ExitStack()
    load = load if load is not None else {"period_days": 42, "activities": []}
    for target, name, kwargs in (
        (config, "local_today", {"return_value": TODAY}),
        (config, "active_event_profile", {"return_value": profile}),
        (config, "race_phase", {"return_value": {"days_remaining": 167}}),
        (garmin_source, "get_client", {"return_value": client or _Client()}),
        (garmin_source, "get_readiness",
         {"return_value": readiness if readiness is not None else _readiness()}),
        (garmin_source, "get_training_load",
         {"return_value": training_load if training_load is not None else TRAINING_LOAD}),
        (garmin_source, "get_recent_load", {"return_value": load}),
        (garmin_source, "reconcile_freshness",
         {"side_effect": lambda rd, tl, recent: (dict(rd or {}), dict(tl or {}))}),
        (garmin_source, "get_sleep_detail", {"return_value": dict(SLEEP)}),
        (garmin_source, "get_hrv_series", {"return_value": {"points": HRV_SERIES}}),
        (db, "get_wellness", {"return_value": wellness if wellness is not None else WELLNESS}),
        (compliance, "week_view", {"return_value": week}),
        (event_readiness, "live", {"return_value": event}),
        (event_readiness, "slow_inputs",
         {"return_value": {"pmc": {"current": {"ctl": 60, "tsb": -8.0},
                                   "interpretation": {"band": "neutral"}},
                           "zones": None, "half_prediction_s": None}}),
    ):
        stack.enter_context(patch.object(target, name, **kwargs))
    rings.clear_cache()
    stack.callback(rings.clear_cache)
    return stack


class SleepBlockTests(unittest.TestCase):
    def test_every_sleep_field_the_screens_need(self) -> None:
        block = rings.sleep_block(SLEEP)
        self.assertEqual(block["score"], 81)
        self.assertEqual(block["duration_min"], 440)
        self.assertEqual(block["label"], "7 h 20")
        self.assertEqual(block["need_min"], 480)
        self.assertEqual(block["pct_of_need"], 92)
        self.assertEqual((block["bedtime"], block["wake_time"]), ("22:50", "06:20"))
        self.assertEqual((block["bedtime_local"], block["wake_local"]),
                         ("2026-12-13T22:50", "2026-12-14T06:20"))
        self.assertEqual(block["in_bed_min"], 450)
        self.assertEqual(block["efficiency_pct"], 98)
        self.assertEqual(block["wake_ups"], 1)
        self.assertEqual(block["stages_min"], {"deep": 75, "rem": 90, "light": 275, "awake": 10})
        self.assertTrue(block["has_timeline"])
        self.assertEqual(block["avg_overnight_hrv_ms"], 61.0)

    def test_the_stage_timeline_is_ordered_with_offsets(self) -> None:
        timeline = rings.sleep_block({**SLEEP, "stages": list(reversed(STAGES))})["stage_timeline"]
        self.assertEqual([seg["stage"] for seg in timeline],
                         ["light", "deep", "awake", "rem", "light"])
        self.assertEqual(timeline[0], {"stage": "light", "start": "22:50", "minutes": 50,
                                       "offset_min": 0})
        self.assertEqual([seg["offset_min"] for seg in timeline], [0, 50, 125, 135, 225])
        self.assertEqual(sum(seg["minutes"] for seg in timeline), 450)

    def test_a_night_garmin_sent_nothing_for_is_all_nulls(self) -> None:
        for empty in (None, {}, "nope", {"hours": None, "stages": None}):
            block = rings.sleep_block(empty)
            self.assertIsNone(block["duration_min"])
            self.assertIsNone(block["need_min"])
            self.assertIsNone(block["pct_of_need"])
            self.assertIsNone(block["bedtime"])
            self.assertIsNone(block["efficiency_pct"])
            self.assertIsNone(block["wake_ups"])
            self.assertEqual(block["stage_timeline"], [])
            self.assertFalse(block["has_timeline"])
            self.assertEqual(block["label"], "—")
            self.assertEqual(block["stages_min"],
                             {"deep": None, "rem": None, "light": None, "awake": None})

    def test_percent_of_need_is_worked_out_when_garmin_left_it_off(self) -> None:
        block = rings.sleep_block({"hours": 6.0, "need_h": 8.0})
        self.assertEqual(block["pct_of_need"], 75)

    def test_a_timeline_with_junk_in_it_keeps_the_good_blocks(self) -> None:
        timeline = rings.stage_timeline([STAGES[0], None, {"stage": "deep"},
                                         {"stage": "rem", "start": "x", "minutes": "many"}])
        self.assertEqual(len(timeline), 1)
        self.assertEqual(rings.stage_timeline("nope"), [])

    def test_wind_down_counts_back_from_the_wake_time(self) -> None:
        plan = rings.wind_down(rings.sleep_block(SLEEP))
        self.assertEqual((plan["start"], plan["lights_out"], plan["wake_time"]),
                         ("21:50", "22:20", "06:20"))
        self.assertEqual(plan["sentence"], "Start winding down at 21:50 for lights out by "
                                           "22:20. That covers 8 h 00 of sleep before a 06:20 wake.")
        self.assertIs(ring_detail.wind_down, rings.wind_down)

    def test_wind_down_wraps_past_midnight_and_needs_both_values(self) -> None:
        late = rings.wind_down({"need_min": 420, "wake_time": "07:15"})
        self.assertEqual((late["lights_out"], late["start"]), ("00:15", "23:45"))
        for block in ({}, None, {"need_min": 480}, {"wake_time": "06:00"},
                      {"need_min": 480, "wake_time": "soon"}):
            self.assertIsNone(rings.wind_down(block))


class SmallPieceTests(unittest.TestCase):
    def test_seven_nights_of_hrv_oldest_first(self) -> None:
        week = rings.hrv_week(HRV_SERIES, TODAY)
        self.assertEqual(len(week), 7)
        self.assertEqual(week[0], {"date": "2026-12-08", "label": "Tue", "value": 58.0})
        self.assertEqual(week[-1], {"date": "2026-12-14", "label": "Mon", "value": 64.0})
        self.assertIsNone(week[2]["value"])                       # a night with no reading

    def test_tonights_value_fills_today_and_nothing_else_is_filled(self) -> None:
        week = rings.hrv_week([], TODAY, tonight=66)
        self.assertEqual([p["value"] for p in week], [None] * 6 + [66.0])
        self.assertEqual([p["value"] for p in rings.hrv_week(None, TODAY)], [None] * 7)

    def test_the_readiness_sentence_follows_the_one_signal(self) -> None:
        self.assertEqual(rings.readiness_sentence({"level": "good"}),
                         "Recovered. Do today's session as planned.")
        self.assertEqual(
            rings.readiness_sentence({"level": "moderate", "reason": "6.2 h sleep"}),
            "A little run down (6.2 h sleep). Do the session and add nothing extra.")
        self.assertEqual(
            rings.readiness_sentence({"level": "poor",
                                      "reason": "training readiness 30; HRV low"}),
            "Run down (training readiness 30, HRV low). Keep today easy.")
        for unknown in ({"level": "unknown"}, {}, None):
            self.assertIn("Go by feel", rings.readiness_sentence(unknown))

    def test_strain_measures_today_against_an_average_day(self) -> None:
        # Garmin's chronic load is a week's worth. A 300 load day on a chronic
        # of 750 is nearly three average days, not 40% of one.
        self.assertAlmostEqual(rings.daily_average_load(750), 750 / 7)
        strain = rings.day_strain(_Client(load_today=300), TODAY.isoformat(), 750)
        self.assertEqual(strain["inputs"]["daily_average_load"], 107)
        self.assertEqual(strain["inputs"]["training_load_today"], 300)
        self.assertEqual(strain["inputs"]["step_goal"], 12000)
        self.assertGreaterEqual(strain["score"], 65)
        self.assertEqual(strain["label"], "Hard")

    def test_strain_without_a_client_or_a_chronic_load_still_answers(self) -> None:
        strain = rings.day_strain(None, TODAY.isoformat(), None)
        self.assertEqual(strain["score"], 0)
        self.assertEqual(strain["inputs"]["daily_average_load"],
                         round(rings.DEFAULT_CHRONIC_LOAD / 7))

    def test_the_training_chip_says_n_of_m_sessions(self) -> None:
        with patch.object(compliance, "week_view", return_value=WEEK) as view:
            chip = rings.training_week({"activities": []}, TODAY)
        self.assertEqual(chip["label"], "2 of 10 sessions this week")
        self.assertEqual((chip["minutes_done"], chip["minutes_planned"], chip["pct"]),
                         (95, 609, 16))
        self.assertEqual((chip["sessions_done"], chip["sessions_planned"],
                          chip["sessions_missed"]), (2, 10, 0))
        self.assertEqual(view.call_args.kwargs["load"], {"activities": []})

    def test_the_training_chip_is_null_when_the_week_cannot_be_read(self) -> None:
        with patch.object(compliance, "week_view", return_value={"error": "locked"}):
            self.assertIsNone(rings.training_week({}, TODAY))
        empty = {**WEEK, "has_plan": False,
                 "sessions": {**WEEK["sessions"], "planned": 0, "done": 0}}
        with patch.object(compliance, "week_view", return_value=empty):
            self.assertEqual(rings.training_week({}, TODAY)["label"],
                             "No sessions planned this week")


class RingsPayloadTests(unittest.TestCase):
    def test_today_gets_every_block(self) -> None:
        with _world():
            payload = rings.get_rings()
        self.assertEqual(set(payload), {"date", "sleep", "readiness", "strain", "training",
                                        "event_ready", "ranges"})
        self.assertEqual(payload["date"], TODAY.isoformat())
        json.dumps(payload)

        sleep = payload["sleep"]
        self.assertEqual((sleep["duration_min"], sleep["need_min"], sleep["pct_of_need"]),
                         (440, 480, 92))
        self.assertEqual((sleep["bedtime"], sleep["wake_time"]), ("22:50", "06:20"))
        self.assertEqual(len(sleep["stage_timeline"]), 5)
        self.assertEqual(sleep["wind_down"]["start"], "21:50")

        ready = payload["readiness"]
        self.assertEqual((ready["score"], ready["label"]), (72, "High"))
        self.assertEqual((ready["hrv_ms"], ready["hrv_weekly_ms"]), (64, 61))
        self.assertEqual(ready["hrv_baseline_ms"], round(sum(r["hrv_ms"] for r in WELLNESS) / 8, 1))
        self.assertEqual((ready["hrv_baseline_low_ms"], ready["hrv_baseline_high_ms"]), (55, 70))
        self.assertEqual((ready["resting_hr_bpm"], ready["resting_hr_baseline_bpm"]), (44, 46.0))
        self.assertEqual(len(ready["hrv_7d"]), 7)
        self.assertEqual(ready["hrv_7d"][-1]["value"], 64.0)
        self.assertEqual(ready["signal"], {"level": "good", "reason": "recovery markers in range",
                                           "downregulate": False})
        self.assertEqual(ready["sentence"], "Recovered. Do today's session as planned.")

        self.assertEqual(payload["training"]["label"], "2 of 10 sessions this week")
        self.assertEqual(payload["event_ready"]["score"], 74)
        self.assertIsInstance(payload["event_ready"]["components"], dict)
        self.assertEqual(payload["strain"]["inputs"]["daily_average_load"], 100)

    def test_a_morning_score_garmin_has_not_dated_today_is_not_shown(self) -> None:
        with _world(readiness=_readiness(fresh=False)):
            ready = rings.get_rings()["readiness"]
        self.assertIsNone(ready["score"])
        self.assertEqual(ready["signal"]["level"], "unknown")
        self.assertIn("Go by feel", ready["sentence"])

    def test_the_event_ring_is_scored_from_the_same_checked_inputs(self) -> None:
        with _world() as stack:
            live = stack.enter_context(patch.object(event_readiness, "live", return_value=V2))
            rings.get_rings()
        kwargs = live.call_args.kwargs
        self.assertEqual(kwargs["load42"], {"period_days": 42, "activities": []})
        self.assertEqual(kwargs["readiness_score"], 72)
        self.assertEqual(kwargs["training_load"]["chronic_load"], 700)

    def test_garmin_being_down_leaves_nulls_not_an_error(self) -> None:
        down = RuntimeError("Garmin did not answer")
        with _world(wellness=[]) as stack:
            for name in ("get_client", "get_readiness", "get_training_load", "get_recent_load"):
                stack.enter_context(patch.object(garmin_source, name, side_effect=down))
            stack.enter_context(patch.object(compliance, "week_view",
                                             side_effect=RuntimeError("locked")))
            stack.enter_context(patch.object(
                event_readiness, "live",
                return_value={"available": False, "components": {}, "reason": "down"}))
            payload = rings.get_rings()
        self.assertIsNone(payload["sleep"]["duration_min"])
        self.assertEqual(payload["sleep"]["stage_timeline"], [])
        self.assertIsNone(payload["sleep"]["wind_down"])
        self.assertIsNone(payload["readiness"]["score"])
        self.assertIsNone(payload["readiness"]["hrv_ms"])
        self.assertIsNone(payload["readiness"]["hrv_baseline_ms"])
        self.assertEqual([p["value"] for p in payload["readiness"]["hrv_7d"]], [None] * 7)
        self.assertIsNone(payload["training"])
        self.assertEqual(payload["event_ready"]["components"], {})
        self.assertEqual(payload["strain"]["score"], 0)
        json.dumps(payload)

    def test_the_last_payload_is_kept_for_the_sheets(self) -> None:
        with _world():
            self.assertIsNone(rings.cached_block("event_ready"))
            payload = rings.get_rings()
            self.assertEqual(rings.cached_block("event_ready"), payload["event_ready"])
            self.assertEqual(rings.cached_block("strain"), payload["strain"])
            self.assertIsNone(rings.cached_block("event_ready", max_age_s=0))
            # A new day or another event never reuses it.
            with patch.object(config, "local_today", return_value=D(2026, 12, 15)):
                self.assertIsNone(rings.cached_block("event_ready"))
            with patch.object(config, "active_event_profile",
                              return_value={"id": "another-event"}):
                self.assertIsNone(rings.cached_block("event_ready"))

    def test_the_legacy_alias_scores_the_active_event(self) -> None:
        marathon = {"event_name": "City Marathon", "mode": "MARATHON",
                    "distances": {"run_km": 42.2}}
        with _world(profile=marathon,
                    load={"activities": [{"sport": "run", "km": 30.0}]}):
            result = rings.t100_readiness({"by_sport": {"run": {"km": 100}}},
                                          {"load_ratio": 1.0}, 80, 30)
        self.assertEqual(result["event_label"], "Marathon")
        self.assertEqual(result["components"]["long_run"]["longest_km"], 30.0)


class DetailTests(unittest.TestCase):
    def test_an_unknown_ring_is_an_error_not_a_crash(self) -> None:
        self.assertEqual(ring_detail.get_detail("mood"), {"error": "unknown ring 'mood'"})
        self.assertIn("error", ring_detail.get_detail(None))

    def test_old_names_still_resolve(self) -> None:
        builders = ring_detail._BUILDERS
        self.assertIs(builders["readiness"], builders["recovery"])
        self.assertIs(builders["t100"], builders["event_ready"])
        self.assertEqual(set(builders), {"recovery", "readiness", "sleep", "strain",
                                         "training", "t100", "event_ready"})

    def test_no_sheet_carries_an_emoji_or_an_em_dash_sentence(self) -> None:
        with _world():
            rings.get_rings()
            for name in ("sleep", "readiness", "strain", "training", "event_ready"):
                sheet = ring_detail.get_detail(name)
                self.assertNotIn("error", sheet, name)
                json.dumps(sheet)
                for row in sheet["contributors"]:
                    self.assertEqual(row["icon"], "", name)
                self.assertNotIn("—", str(sheet.get("insight") or ""), name)

    # -- sleep ---------------------------------------------------------------

    def test_the_sleep_screen_has_its_stat_cards_chips_and_timeline(self) -> None:
        with _world():
            sheet = ring_detail.get_detail("sleep")
        self.assertEqual((sheet["name"], sheet["score"], sheet["label"]), ("sleep", 81, "7 h 20"))
        detail = sheet["detail"]
        self.assertEqual((detail["duration_min"], detail["need_min"], detail["pct_of_need"]),
                         (440, 480, 92))
        self.assertEqual((detail["bedtime"], detail["wake_time"]), ("22:50", "06:20"))
        self.assertEqual((detail["deep_min"], detail["rem_min"], detail["light_min"],
                          detail["awake_min"]), (75, 90, 275, 10))
        self.assertEqual((detail["efficiency_pct"], detail["wake_ups"]), (98, 1))
        self.assertEqual(len(detail["stage_timeline"]), 5)
        self.assertTrue(detail["has_timeline"])
        self.assertEqual(detail["wind_down"]["start"], "21:50")
        self.assertEqual(len(detail["hours_7d"]), 7)
        self.assertEqual(sheet["respiratory_rate"], 14.0)
        self.assertEqual([s["label"] for s in sheet["stages"]], ["Deep", "REM", "Light", "Awake"])
        self.assertEqual(sheet["stages"][0]["hours"], 1.25)
        self.assertIn("short of your sleep need", sheet["insight"])

    def test_the_sleep_screen_survives_a_night_with_no_data(self) -> None:
        with _world(readiness={"sleep": {}}) as stack:
            stack.enter_context(patch.object(garmin_source, "get_sleep_detail",
                                             side_effect=RuntimeError("down")))
            sheet = ring_detail.get_detail("sleep")
        detail = sheet["detail"]
        self.assertIsNone(sheet["score"])
        self.assertIsNone(detail["duration_min"])
        self.assertIsNone(detail["bedtime"])
        self.assertEqual(detail["stage_timeline"], [])
        self.assertIsNone(detail["wind_down"])
        self.assertIsNone(sheet["insight"])

    def test_the_sleep_insight_is_plain(self) -> None:
        self.assertIn("met your sleep need", ring_detail._sleep_insight(480, 480))
        self.assertIn("about 1 h 30 short", ring_detail._sleep_insight(390, 480))
        self.assertIn("45 min short", ring_detail._sleep_insight(435, 480))
        self.assertIn("20 min short", ring_detail._sleep_insight(460, 480))
        self.assertIsNone(ring_detail._sleep_insight(None, 480))

    # -- readiness -----------------------------------------------------------

    def test_the_readiness_screen_has_hrv_resting_hr_chips_and_a_sentence(self) -> None:
        with _world():
            sheet = ring_detail.get_detail("readiness")
        self.assertEqual((sheet["name"], sheet["title"], sheet["score"]),
                         ("recovery", "Readiness", 72))
        detail = sheet["detail"]
        baseline = round(sum(r["hrv_ms"] for r in WELLNESS) / 8, 1)
        self.assertEqual(detail["hrv"]["ms"], 64)
        self.assertEqual(detail["hrv"]["baseline_ms"], baseline)
        self.assertEqual(detail["hrv"]["delta_pct"], round((64 - baseline) / baseline * 100))
        self.assertEqual((detail["hrv"]["balanced_low_ms"], detail["hrv"]["balanced_high_ms"]),
                         (55, 70))
        self.assertEqual(detail["hrv"]["status"], "Balanced")
        self.assertEqual(detail["resting_hr"], {"bpm": 44, "baseline_bpm": 46.0,
                                                "delta_bpm": -2.0})
        self.assertEqual(detail["chips"]["sleep"], {"score": 81, "duration_min": 440,
                                                    "label": "7 h 20"})
        self.assertEqual(detail["chips"]["load"], {"acute": 620, "chronic": 700, "ratio": 0.89,
                                                   "label": "Steady"})
        self.assertEqual(detail["chips"]["form"], {"tsb": -8.0, "label": "neutral"})
        self.assertEqual(len(detail["hrv_7d"]), 7)
        self.assertEqual(detail["hrv_7d"][-1], {"date": "2026-12-14", "value": 64, "label": "Mon"})
        self.assertEqual(detail["sentence"], "Recovered. Do today's session as planned.")
        self.assertEqual(detail["signal"]["level"], "good")
        self.assertEqual([c["title"] for c in sheet["charts"]],
                         ["Readiness, last 7 days", "HRV, last 7 days", "Resting HR, last 7 days"])

    def test_the_readiness_screen_follows_the_rings_freshness_rule(self) -> None:
        with _world(readiness=_readiness(fresh=False)):
            sheet = ring_detail.get_detail("recovery")
        self.assertIsNone(sheet["score"])
        self.assertEqual(sheet["detail"]["last_known_score"], 72)
        self.assertIn("Go by feel", sheet["detail"]["sentence"])

    def test_the_readiness_screen_survives_garmin_being_down(self) -> None:
        down = RuntimeError("down")
        with _world(wellness=[]) as stack:
            for name in ("get_client", "get_readiness", "get_training_load", "get_recent_load",
                         "get_hrv_series"):
                stack.enter_context(patch.object(garmin_source, name, side_effect=down))
            stack.enter_context(patch.object(event_readiness, "slow_inputs",
                                             return_value={"pmc": None}))
            sheet = ring_detail.get_detail("readiness")
        detail = sheet["detail"]
        self.assertIsNone(sheet["score"])
        self.assertIsNone(detail["hrv"]["ms"])
        self.assertIsNone(detail["hrv"]["delta_pct"])
        self.assertIsNone(detail["resting_hr"]["delta_bpm"])
        self.assertEqual(detail["chips"]["load"]["label"], None)
        self.assertEqual(detail["chips"]["form"], {"tsb": None, "label": None})
        self.assertEqual(len(detail["hrv_7d"]), 7)
        self.assertTrue(all(p["value"] is None for p in detail["hrv_7d"]))

    def test_the_load_chip_is_rounded_for_the_page(self) -> None:
        raw = {"acute_load": 612.4, "chronic_load": 700.49, "load_ratio": 0.874285,
               "freshness": CURRENT}
        with _world(training_load=raw):
            chip = ring_detail.get_detail("readiness")["detail"]["chips"]["load"]
        self.assertEqual(chip, {"acute": 612, "chronic": 700, "ratio": 0.87, "label": "Steady"})

    def test_the_load_chip_reads_low_steady_or_high(self) -> None:
        self.assertEqual([ring_detail._load_label(r) for r in (0.6, 0.8, 1.0, 1.3, 1.5, None, True)],
                         ["Low", "Steady", "Steady", "Steady", "High", None, None])

    # -- training ------------------------------------------------------------

    def test_the_training_screen_is_the_week_view(self) -> None:
        with _world():
            sheet = ring_detail.get_detail("training")
        self.assertEqual((sheet["name"], sheet["score"], sheet["unit"]), ("training", 16, "%"))
        self.assertEqual(sheet["label"], "2 of 10 sessions this week")
        self.assertEqual(sheet["detail"], WEEK)
        self.assertEqual([c["label"] for c in sheet["contributors"]],
                         ["Swim", "Bike", "Run", "Lift"])
        self.assertEqual(sheet["contributors"][0]["value"], 0.8)
        self.assertEqual(sheet["contributors"][0]["fmt"], "2 h 35 planned")
        self.assertEqual(sheet["insight"], "Nothing missed so far this week.")

    def test_the_training_insight_names_misses_and_unread_activities(self) -> None:
        missed = {**WEEK, "sessions": {**WEEK["sessions"], "missed": 2}}
        with _world(week=missed):
            self.assertEqual(ring_detail.get_detail("training")["insight"],
                             "2 planned sessions missed so far this week.")
        with _world(week={**WEEK, "activities_ok": False}):
            self.assertIn("nothing is shown as missed",
                          ring_detail.get_detail("training")["insight"])
        with _world(week={**WEEK, "has_plan": False}):
            self.assertEqual(ring_detail.get_detail("training")["insight"],
                             "No plan is stored for this week.")

    def test_a_week_that_cannot_be_read_is_an_error_sheet(self) -> None:
        with _world(week={"error": "OperationalError: locked"}):
            sheet = ring_detail.get_detail("training")
        self.assertFalse(sheet["available"])
        self.assertIn("could not be read", sheet["error"])

    # -- event readiness -----------------------------------------------------

    def test_the_70_3_sheet_lists_each_part_with_its_sentence(self) -> None:
        with _world():
            sheet = ring_detail.get_detail("event_ready")
        self.assertEqual((sheet["title"], sheet["score"], sheet["version"]),
                         ("70.3 readiness", 74, 2))
        self.assertEqual(sheet["label"], "Close, 167 days out")
        self.assertEqual([c["label"] for c in sheet["contributors"]],
                         ["Plan adherence", "Durability", "Goal pace", "Fitness trend"])
        self.assertEqual(sheet["contributors"][0]["fmt"],
                         V2["components"]["adherence"]["sentence"])
        self.assertIsNone(sheet["contributors"][2]["value"])            # no data, no number
        self.assertEqual([p["label"] for p in sheet["charts"][0]["points"]],
                         ["Plan adherence", "Durability", "Fitness trend"])
        self.assertEqual(sheet["insight"], V2["limiter_note"])
        self.assertEqual(sheet["components"], V2["components"])
        self.assertEqual((sheet["limiter"], sheet["phase"], sheet["weeks_out"],
                          sheet["days_left"]), ("adherence", "base", 23, 167))

    def test_the_sheet_shows_the_number_the_ring_showed(self) -> None:
        with _world() as stack:
            rings.get_rings()
            # Anything scored after the ring was drawn must not reach the sheet.
            stack.enter_context(patch.object(event_readiness, "live",
                                             return_value={**V2, "score": 12}))
            self.assertEqual(ring_detail.get_detail("event_ready")["score"], 74)
            rings.clear_cache()
            self.assertEqual(ring_detail.get_detail("t100")["score"], 12)

    def test_an_unavailable_event_is_an_error_with_empty_components(self) -> None:
        nothing = {"available": False, "components": {},
                   "reason": "the active event profile has no usable race distances"}
        with _world(event=nothing):
            sheet = ring_detail.get_detail("event_ready")
        self.assertEqual(sheet["components"], {})
        self.assertIn("no usable race distances", sheet["error"])

    def test_other_events_keep_the_volume_sheet(self) -> None:
        marathon = {"event_name": "City Marathon", "mode": "MARATHON",
                    "distances": {"run_km": 42.2}}
        volume = event_readiness.readiness(
            load14={"by_sport": {"run": {"km": 60.0}}}, training_load={"load_ratio": 1.0},
            readiness_score=72, days_left=30, profile=marathon,
            activities=[{"sport": "run", "km": 18.0}])
        with _world(profile=marathon, event=volume) as stack:
            stack.enter_context(patch.object(config, "race_phase",
                                             return_value={"days_remaining": 30}))
            sheet = ring_detail.get_detail("event_ready")
        self.assertEqual((sheet["title"], sheet["version"]), ("Marathon readiness", 1))
        self.assertEqual([c["label"] for c in sheet["contributors"]],
                         ["Run volume", "Longest run", "Load balance (ACWR)", "Readiness"])
        self.assertEqual(sheet["insight"], volume["limiter_note"])
        self.assertIn("Run volume", sheet["insight"])
        self.assertTrue(sheet["label"].endswith("30 days out"))

    # -- strain --------------------------------------------------------------

    def test_the_strain_sheet_reuses_the_rings_score_and_step_goal(self) -> None:
        with _world():
            ring = rings.get_rings()["strain"]
            sheet = ring_detail.get_detail("strain")
        self.assertEqual(sheet["score"], ring["score"])
        steps = next(c for c in sheet["contributors"] if c["label"] == "Steps")
        self.assertEqual(steps["fmt"], "goal 12,000")
        self.assertEqual(steps["pct"], 75.0)
        load = next(c for c in sheet["contributors"] if c["label"] == "Training load today")
        self.assertEqual(load["fmt"], "an average day is about 100")
        self.assertEqual(len(sheet["charts"][0]["points"]), 14)

    def test_the_strain_sheet_survives_garmin_being_down(self) -> None:
        down = RuntimeError("down")
        with _world() as stack:
            for name in ("get_client", "get_training_load", "get_recent_load"):
                stack.enter_context(patch.object(garmin_source, name, side_effect=down))
            sheet = ring_detail.get_detail("strain")
        self.assertEqual(sheet["score"], 0)
        self.assertEqual(sheet["stages"], [])
        self.assertIn("No heart-rate training recorded", sheet["insight"])

    def test_the_strain_sheet_scores_from_checked_load_when_the_ring_is_gone(self) -> None:
        with _world(training_load={"chronic_load": 700, "freshness": STALE}):
            sheet = ring_detail.get_detail("strain")
        # Load Garmin has not recalculated is dropped, so the default applies.
        load = next(c for c in sheet["contributors"] if c["label"] == "Training load today")
        self.assertEqual(load["fmt"], f"an average day is about {round(450 / 7)}")


if __name__ == "__main__":
    unittest.main()
