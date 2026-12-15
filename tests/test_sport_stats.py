from __future__ import annotations

import datetime
import json
import pathlib
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import db, garmin_source, hevy_connector, routes_stats, sport_stats as ss, zones
from app import strength_weights as sw


TODAY = datetime.date(2026, 12, 13)          # a Sunday; this week began Mon 7 Dec
WEEKS = 6


def _act(date: str, sport: str, *, km: float | None = None, minutes: float = 60,
         moving: float | None = None, hr: int | None = None, load: float | None = None,
         power: int | None = None, norm: int | None = None, name: str | None = None,
         **extra) -> dict:
    entry = {"date": date, "sport": sport, "km": km, "minutes": minutes,
             "moving_minutes": moving, "hr_avg": hr, "load": load,
             "name": name or f"{sport} {date}", "activity_id": hash((date, sport, km)) % 10**6,
             **extra}
    if power:
        entry["avg_power_w"] = power
    if norm:
        entry["norm_power_w"] = norm
    return entry


ACTIVITIES = [
    # this week (Mon 7 Dec)
    _act("2026-12-12", "bike", km=75.0, minutes=180, moving=175, hr=138, load=210,
         power=165, norm=178),
    _act("2026-12-10", "run", km=10.0, minutes=50, hr=150, load=120),
    _act("2026-12-08", "swim", km=2.0, minutes=50, moving=38, hr=128, load=60),
    _act("2026-12-07", "strength", minutes=45, hr=110, load=30),
    # last week (Mon 30 Nov)
    _act("2026-12-06", "run", km=16.0, minutes=88, hr=148, load=160),
    _act("2026-12-03", "run", km=8.0, minutes=42, hr=152, load=90),
    _act("2026-12-02", "bike", km=None, minutes=60, hr=135, load=80, power=150),
    _act("2026-12-01", "swim", km=1.5, minutes=40, moving=30, load=45),
    # three weeks back (Mon 16 Nov); the week of 23 Nov is empty on purpose
    _act("2026-11-18", "run", km=8.0, minutes=44, hr=151, load=85),
    _act("2026-11-17", "swim", km=1.0, minutes=30, moving=21),
    _act("2026-11-16", "mobility", minutes=15),
    # outside a six-week window
    _act("2026-09-01", "run", km=30.0, minutes=180),
]

MARKERS = {"vo2_max_running": 55.4, "vo2_max_cycling": 52.0, "vo2_as_of": "2026-12-10",
           "cycling_ftp_w": 232,
           "race_predictions": {"5K": "19:58", "10K": "41:30", "Half": "1:32:10",
                                "Marathon": "3:15:00"}}
ZONES = {"lt_hr": 172, "lt_speed_mps": 3.704, "ftp_w": 232, "max_hr": 195}
TARGETS = {"run_goal_min_per_km": "4:41", "swim_goal_per_100m": "1:57",
           "bike_hr_bpm": [142, 152]}


def _set(lb: float, reps: int, kind: str = "normal") -> dict:
    return {"weight_kg": sw.lb_to_kg(lb), "reps": reps, "type": kind}


def _workout(date: str, exercises: list) -> dict:
    return {"id": f"w-{date}", "start_time": f"{date}T18:00:00Z", "title": "Full Body",
            "exercises": [{"exercise_template_id": t[:6].upper(), "title": t, "sets": sets}
                          for t, sets in exercises]}


WORKOUTS = [
    _workout("2026-12-04", [
        ("Front Squat (Barbell)", [_set(45, 10, "warmup"), _set(185, 5), _set(185, 5)]),
        ("Dumbbell Row", [_set(70, 10), _set(70, 10)]),
        ("Incline Bench Press (Dumbbell)", [_set(55, 8)]),
    ]),
    _workout("2026-11-30", [
        ("Front Squat (Barbell)", [_set(175, 5), _set(175, 5)]),
        ("Lat Pulldown (Cable)", [_set(120, 10)]),
    ]),
    _workout("2026-11-18", [
        ("Front Squat (Barbell)", [_set(165, 5)]),
        ("Dumbbell Row", [_set(65, 10)]),
        ("Lateral Raise (Dumbbell)", [_set(15, 15), _set(15, 15)]),
    ]),
    _workout("2026-09-01", [
        ("Zercher Squat", [_set(135, 8)]),
        ("Front Squat (Barbell)", [_set(155, 5)]),
    ]),
]


def _by_week(rows: list) -> dict:
    return {row["week_of"]: row for row in rows}


class HelperTests(unittest.TestCase):
    def test_weeks_are_mondays_oldest_first_ending_this_week(self) -> None:
        starts = ss.week_starts(TODAY, 3)
        self.assertEqual([d.isoformat() for d in starts],
                         ["2026-11-23", "2026-11-30", "2026-12-07"])
        self.assertTrue(all(d.weekday() == 0 for d in starts))

    def test_weeks_are_clamped(self) -> None:
        self.assertEqual(ss.clamp_weeks("12"), 12)
        self.assertEqual(ss.clamp_weeks(1), ss.MIN_WEEKS)
        self.assertEqual(ss.clamp_weeks(10**9), ss.MAX_WEEKS)
        self.assertEqual(ss.clamp_weeks("nope"), ss.DEFAULT_WEEKS)
        self.assertEqual(ss.clamp_weeks(None), ss.DEFAULT_WEEKS)

    def test_clock_round_trips(self) -> None:
        self.assertEqual(ss.clock(117), "1:57")
        self.assertEqual(ss.clock(5960), "1:39:20")
        self.assertIsNone(ss.clock(None))
        self.assertIsNone(ss.clock(0))
        self.assertEqual(ss.clock_to_seconds("1:57"), 117)
        self.assertEqual(ss.clock_to_seconds("4:41/km"), 281)
        self.assertEqual(ss.clock_to_seconds("1:39:20"), 5960)
        for junk in ("", None, "fast", "1:75", "open", "4"):
            self.assertIsNone(ss.clock_to_seconds(junk), junk)


class TrendTests(unittest.TestCase):
    ROWS = [{"week_of": "2026-11-23", "partial": False, "hours": 6.0, "pace": 300},
            {"week_of": "2026-11-30", "partial": False, "hours": 8.0, "pace": 290},
            {"week_of": "2026-12-07", "partial": True, "hours": 1.0, "pace": 280}]

    def test_a_rate_includes_the_week_in_progress(self) -> None:
        trend = ss._trend(self.ROWS, "pace", unit="sec_per_km", lower_is_better=True)
        self.assertEqual((trend["latest"], trend["latest_week_of"]), (280, "2026-12-07"))
        self.assertEqual((trend["change"], trend["improving"]), (-20, True))

    def test_a_total_is_judged_on_finished_weeks_only(self) -> None:
        # One hour by Tuesday is not a collapse from eight.
        trend = ss._trend(self.ROWS, "hours", unit="hours", lower_is_better=False, totals=True)
        self.assertEqual((trend["latest"], trend["latest_week_of"]), (8.0, "2026-11-30"))
        self.assertEqual((trend["change"], trend["improving"]), (2.0, True))
        self.assertEqual(trend["weeks_with_data"], 2)
        # The chart still gets every row, with the unfinished one marked.
        self.assertEqual([(p["value"], p["partial"]) for p in trend["series"]],
                         [(6.0, False), (8.0, False), (1.0, True)])

    def test_a_window_of_zeros_is_not_a_trend(self) -> None:
        rows = [{**row, "hours": 0} for row in self.ROWS]
        trend = ss._trend(rows, "hours", unit="hours", lower_is_better=False, totals=True)
        self.assertFalse(trend["has_data"])
        self.assertIsNone(trend["latest"])
        self.assertEqual(len(trend["series"]), 3)
        lift = ss.lift_section([], today=TODAY, weeks=WEEKS)
        self.assertFalse(lift["tonnage_trend"]["has_data"])


class SwimTests(unittest.TestCase):
    def setUp(self) -> None:
        self.swim = ss.swim_section(ACTIVITIES, today=TODAY, weeks=WEEKS, targets=TARGETS)
        self.weeks = _by_week(self.swim["weekly"])

    def test_every_week_has_a_row_even_an_empty_one(self) -> None:
        self.assertEqual(len(self.swim["weekly"]), WEEKS)
        empty = self.weeks["2026-11-23"]
        self.assertEqual((empty["sessions"], empty["meters"], empty["hours"]), (0, 0, 0.0))
        self.assertIsNone(empty["sec_per_100m"])
        self.assertTrue(self.weeks["2026-12-07"]["partial"])
        self.assertFalse(self.weeks["2026-11-30"]["partial"])

    def test_weekly_distance_and_time(self) -> None:
        week = self.weeks["2026-12-07"]
        self.assertEqual((week["sessions"], week["meters"], week["km"]), (1, 2000, 2.0))
        self.assertEqual(week["minutes"], 50)
        self.assertEqual(week["hours"], 0.83)

    def test_pace_uses_swim_time_not_time_at_the_wall(self) -> None:
        # 38 moving minutes over 2000 m is 1:54/100 m. The 50-minute timer
        # would say 2:30.
        week = self.weeks["2026-12-07"]
        self.assertEqual(week["sec_per_100m"], 114)
        self.assertEqual(week["pace_label"], "1:54")
        self.assertEqual(self.swim["pace_basis"], "moving_time")

    def test_the_pace_trend_reads_faster_as_improving(self) -> None:
        trend = self.swim["pace_trend"]
        self.assertTrue(trend["has_data"])
        self.assertEqual(trend["unit"], "sec_per_100m")
        self.assertEqual((trend["first"], trend["latest"]), (126, 114))
        self.assertEqual(trend["change"], -12.0)
        self.assertTrue(trend["improving"])
        self.assertEqual(trend["best_label"], "1:54")
        self.assertEqual(len(trend["series"]), WEEKS)
        self.assertEqual(trend["weeks_with_data"], 3)

    def test_longest_swim(self) -> None:
        longest = self.swim["longest"]
        self.assertEqual((longest["meters"], longest["date"], longest["by"]),
                         (2000, "2026-12-08", "distance"))

    def test_css_is_not_invented(self) -> None:
        css = self.swim["css"]
        self.assertFalse(css["has_data"])
        self.assertIsNone(css["value"])
        self.assertIn("400 m", css["reason"])

    def test_the_goal_pace_comes_from_the_profile(self) -> None:
        self.assertEqual(self.swim["goal_pace"],
                         {"has_data": True, "unit": "sec_per_100m", "value": 117,
                          "label": "1:57"})

    def test_an_absurd_swim_counts_for_volume_but_not_for_pace(self) -> None:
        odd = [_act("2026-12-08", "swim", km=0.1, minutes=30, moving=28),
               _act("2026-12-09", "swim", km=3.0, minutes=20, moving=20)]
        swim = ss.swim_section(odd, today=TODAY, weeks=WEEKS)
        week = _by_week(swim["weekly"])["2026-12-07"]
        self.assertEqual(week["meters"], 3100)
        self.assertIsNone(week["sec_per_100m"])
        self.assertFalse(swim["pace_trend"]["has_data"])


class BikeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.bike = ss.bike_section(ACTIVITIES, today=TODAY, weeks=WEEKS, markers=MARKERS,
                                    zones=ZONES, targets=TARGETS)
        self.weeks = _by_week(self.bike["weekly"])

    def test_weekly_hours_include_rides_with_no_distance(self) -> None:
        indoor = self.weeks["2026-11-30"]
        self.assertEqual((indoor["sessions"], indoor["hours"], indoor["km"]), (1, 1.0, 0.0))
        self.assertIsNone(indoor["kmh"])
        self.assertEqual(indoor["avg_power_w"], 150)

    def test_speed_uses_moving_time(self) -> None:
        self.assertEqual(self.weeks["2026-12-07"]["kmh"], 25.7)   # 75 km in 175 min

    def test_power_and_heart_rate_where_present(self) -> None:
        week = self.weeks["2026-12-07"]
        self.assertEqual((week["avg_power_w"], week["best_norm_power_w"], week["hr_avg"]),
                         (165, 178, 138))
        self.assertTrue(self.bike["power_trend"]["has_data"])
        self.assertEqual(self.bike["power_trend"]["change"], 15.0)
        self.assertEqual(self.bike["best_norm_power"]["watts"], 178)
        self.assertIsNone(self.weeks["2026-11-23"]["avg_power_w"])

    def test_longest_ride_is_by_time(self) -> None:
        longest = self.bike["longest"]
        self.assertEqual((longest["by"], longest["minutes"], longest["hours"], longest["km"]),
                         ("duration", 180, 3.0, 75.0))

    def test_ftp_and_vo2max_come_from_garmin(self) -> None:
        self.assertEqual(self.bike["ftp"], {"has_data": True, "watts": 232, "source": "Garmin"})
        self.assertEqual(self.bike["vo2max"], {"has_data": True, "value": 52.0})
        self.assertEqual(self.bike["goal_hr"]["low"], 142)

    def test_ftp_falls_back_to_the_zones_read(self) -> None:
        bike = ss.bike_section(ACTIVITIES, today=TODAY, weeks=WEEKS, markers={}, zones=ZONES)
        self.assertEqual(bike["ftp"]["watts"], 232)

    def test_missing_markers_are_null_with_flags(self) -> None:
        bike = ss.bike_section(ACTIVITIES, today=TODAY, weeks=WEEKS)
        self.assertEqual(bike["ftp"], {"has_data": False, "watts": None, "source": None})
        self.assertFalse(bike["vo2max"]["has_data"])
        self.assertFalse(bike["goal_hr"]["has_data"])
        self.assertTrue(bike["has_data"])


class RunTests(unittest.TestCase):
    def setUp(self) -> None:
        self.run = ss.run_section(ACTIVITIES, today=TODAY, weeks=WEEKS, markers=MARKERS,
                                  zones=ZONES, targets=TARGETS)
        self.weeks = _by_week(self.run["weekly"])

    def test_weekly_km(self) -> None:
        self.assertEqual(self.weeks["2026-11-30"]["km"], 24.0)
        self.assertEqual(self.weeks["2026-11-30"]["sessions"], 2)
        self.assertEqual(self.weeks["2026-12-07"]["km"], 10.0)
        self.assertEqual(self.weeks["2026-11-23"]["km"], 0.0)
        self.assertEqual(self.run["totals"]["km"], 42.0)

    def test_weekly_pace_is_distance_weighted(self) -> None:
        # 88 + 42 minutes over 24 km is 5:25/km.
        self.assertEqual(self.weeks["2026-11-30"]["sec_per_km"], 325)
        self.assertEqual(self.weeks["2026-11-30"]["pace_label"], "5:25")
        self.assertEqual(self.weeks["2026-12-07"]["pace_label"], "5:00")

    def test_pace_trend(self) -> None:
        trend = self.run["pace_trend"]
        self.assertEqual((trend["first"], trend["latest"], trend["change"]), (330, 300, -30.0))
        self.assertTrue(trend["improving"])
        self.assertEqual(trend["latest_label"], "5:00")

    def test_longest_run_ignores_runs_outside_the_window(self) -> None:
        self.assertEqual(self.run["longest"]["km"], 16.0)
        self.assertEqual(self.run["longest"]["date"], "2026-12-06")

    def test_vo2max_predictions_and_threshold(self) -> None:
        self.assertEqual(self.run["vo2max"],
                         {"has_data": True, "value": 55.4, "as_of": "2026-12-10"})
        half = next(i for i in self.run["race_predictions"]["items"] if i["distance"] == "Half")
        self.assertEqual((half["seconds"], half["label"], half["pace_label"]),
                         (5530, "1:32:10", "4:22"))
        self.assertEqual(len(self.run["race_predictions"]["items"]), 4)
        self.assertEqual(self.run["threshold"]["pace_sec_per_km"], 270)
        self.assertEqual(self.run["threshold"]["pace_label"], "4:30")
        self.assertEqual(self.run["threshold"]["hr_bpm"], 172)
        self.assertEqual(self.run["goal_pace"]["value"], 281)

    def test_nothing_from_garmin_means_flags_not_guesses(self) -> None:
        run = ss.run_section([], today=TODAY, weeks=WEEKS)
        self.assertFalse(run["has_data"])
        self.assertEqual(len(run["weekly"]), WEEKS)
        for key in ("vo2max", "race_predictions", "threshold", "goal_pace", "pace_trend",
                    "longest"):
            self.assertFalse(run[key]["has_data"], key)
        self.assertIsNone(run["threshold"]["pace_label"])
        self.assertEqual(run["race_predictions"]["items"], [])
        self.assertEqual(run["totals"]["avg_km_per_week"], 0.0)


class LiftTests(unittest.TestCase):
    def setUp(self) -> None:
        self.lift = ss.lift_section(WORKOUTS, today=TODAY, weeks=WEEKS, activities=ACTIVITIES)
        self.weeks = _by_week(self.lift["weekly"])

    def test_weekly_tonnage_is_zero_filled(self) -> None:
        self.assertEqual(len(self.lift["weekly"]), WEEKS)
        # 30 Nov week: 175x5x2 + 120x10, plus 4 Dec: 45x10 + 185x5x2 + 70x10x2 + 55x8.
        self.assertEqual(self.weeks["2026-11-30"]["tonnage_lb"], 2950 + 4140)
        self.assertEqual(self.weeks["2026-11-30"]["sessions"], 2)
        self.assertEqual(self.weeks["2026-11-23"]["tonnage_lb"], 0)
        self.assertEqual(self.weeks["2026-11-23"]["sessions"], 0)
        self.assertEqual(self.weeks["2026-12-07"]["tonnage_lb"], 0)
        self.assertEqual(self.lift["unit"], "lb")

    def test_garmin_strength_sessions_sit_beside_the_hevy_ones(self) -> None:
        # Garmin saw a lift this week that Hevy has not logged.
        week = self.weeks["2026-12-07"]
        self.assertEqual((week["sessions"], week["garmin_sessions"], week["garmin_hours"]),
                         (0, 1, 0.75))

    def test_estimated_1rm_series_for_a_main_lift(self) -> None:
        e1rm = self.lift["e1rm"]
        self.assertTrue(e1rm["has_data"])
        self.assertTrue(e1rm["is_estimate"])
        squat = e1rm["lifts"][0]
        self.assertEqual(squat["exercise"], "Front Squat (Barbell)")
        self.assertEqual([p["date"] for p in squat["series"]],
                         ["2026-11-18", "2026-11-30", "2026-12-04"])
        # Epley: 185 x (1 + 5/30).
        self.assertEqual(squat["latest_e1rm_lb"], 215.8)
        self.assertEqual(squat["first_e1rm_lb"], 192.5)
        self.assertEqual(squat["change_lb"], 23.3)
        self.assertEqual(squat["series"][-1]["weight_lb"], 185.0)

    def test_a_lift_done_once_in_the_window_has_no_trend(self) -> None:
        names = [lift["exercise"] for lift in self.lift["e1rm"]["lifts"]]
        self.assertIn("Dumbbell Row", names)
        self.assertNotIn("Lat Pulldown (Cable)", names)
        self.assertNotIn("Zercher Squat", names)

    def test_a_warm_up_never_becomes_a_data_point(self) -> None:
        series = ss.e1rm_series([_workout("2026-12-04", [
            ("Front Squat (Barbell)", [_set(300, 1, "warmup"), _set(185, 5)])])])
        self.assertEqual(series["Front Squat (Barbell)"][0]["weight_lb"], 185.0)

    def test_high_rep_sets_are_not_extrapolated(self) -> None:
        series = ss.e1rm_series(WORKOUTS)
        self.assertNotIn("Lateral Raise (Dumbbell)", series)

    def test_compound_lifts_lead(self) -> None:
        series = {"Biceps Curl": [{"date": f"2026-12-0{i}", "e1rm_lb": 50.0 + i,
                                   "weight_lb": 40.0, "reps": 8} for i in range(1, 6)],
                  "Deadlift (Barbell)": [{"date": "2026-12-01", "e1rm_lb": 300.0,
                                          "weight_lb": 260.0, "reps": 5},
                                         {"date": "2026-12-08", "e1rm_lb": 310.0,
                                          "weight_lb": 270.0, "reps": 5}]}
        self.assertEqual([lift["exercise"] for lift in ss.main_lifts(series)],
                         ["Deadlift (Barbell)", "Biceps Curl"])

    def test_records_and_stale_lifts_come_from_lifting_stats(self) -> None:
        records = {r["exercise"]: r for r in self.lift["records"]}
        self.assertEqual(records["Front Squat (Barbell)"]["best_weight_lb"], 185.0)
        stale = {s["exercise"] for s in self.lift["stale"]}
        self.assertEqual(stale, {"Zercher Squat"})

    def test_push_pull_is_reported_without_injury_wording(self) -> None:
        balance = self.lift["push_pull"]
        self.assertEqual((balance["push_sets"], balance["pull_sets"]), (1, 4))
        self.assertEqual(balance["pull_per_push"], 4.0)
        self.assertEqual(balance["verdict"], "Pull heavy.")
        self.assertNotIn("shoulder", json.dumps(self.lift).lower())

    def test_an_unlifted_current_week_does_not_break_the_streak(self) -> None:
        # Lifts in the weeks of 16 Nov and 30 Nov; 23 Nov was skipped.
        self.assertEqual(self.lift["consistency"]["current_week_streak"], 1)
        steady = [_workout(d, [("Dumbbell Row", [_set(70, 10)])])
                  for d in ("2026-12-02", "2026-11-25", "2026-11-18")]
        lift = ss.lift_section(steady, today=TODAY, weeks=WEEKS)
        self.assertEqual(lift["consistency"]["current_week_streak"], 3)
        lapsed = ss.lift_section(steady[1:], today=TODAY, weeks=WEEKS)
        self.assertEqual(lapsed["consistency"]["current_week_streak"], 0)

    def test_an_evening_lift_is_filed_on_the_athletes_day(self) -> None:
        # 19:30 on Sunday 6 Dec in Vancouver is 03:30 UTC on Monday the 7th.
        late = [{"id": "w-late", "start_time": "2026-12-07T03:30:00+00:00", "title": "Full Body",
                 "exercises": [{"exercise_template_id": "FS", "title": "Front Squat (Barbell)",
                                "sets": [_set(185, 5), _set(185, 5)]}]},
                _workout("2026-11-30", [("Front Squat (Barbell)", [_set(175, 5)])])]
        local = ss.lift_section(late, today=TODAY, weeks=WEEKS,
                                tz=ZoneInfo("America/Vancouver"))
        weeks = _by_week(local["weekly"])
        self.assertEqual((weeks["2026-11-30"]["sessions"], weeks["2026-11-30"]["tonnage_lb"]),
                         (2, 1850 + 875))
        self.assertEqual(weeks["2026-12-07"]["sessions"], 0)
        self.assertEqual(local["records"][0]["pr_date"], "2026-12-06")
        self.assertEqual(local["e1rm"]["lifts"][0]["latest_date"], "2026-12-06")
        self.assertEqual(local["consistency"]["last_session"], "2026-12-06")
        # With no zone given the dates are Hevy's own.
        utc = _by_week(ss.lift_section(late, today=TODAY, weeks=WEEKS)["weekly"])
        self.assertEqual(utc["2026-12-07"]["sessions"], 1)

    def test_localising_never_loses_or_edits_a_workout(self) -> None:
        odd = [{"id": 1, "start_time": "soon"}, {"id": 2}, None, "x",
               {"id": 3, "start_time": "2026-12-04"}]
        out = ss.localise_workouts(odd, ZoneInfo("America/Vancouver"))
        self.assertEqual([w["id"] for w in out], [1, 2, 3])
        self.assertEqual(out[0]["start_time"], "soon")
        self.assertEqual(out[2]["start_time"], "2026-12-04")
        original = WORKOUTS[0]["start_time"]
        ss.localise_workouts(WORKOUTS, ZoneInfo("America/Vancouver"))
        self.assertEqual(WORKOUTS[0]["start_time"], original)
        self.assertEqual(ss.localise_workouts(None, None), [])

    def test_hevy_disconnected_keeps_the_shape(self) -> None:
        lift = ss.lift_section([], today=TODAY, weeks=WEEKS, connected=False,
                               reason="HEVY_API_KEY is not configured")
        self.assertFalse(lift["has_data"])
        self.assertFalse(lift["connected"])
        self.assertEqual(lift["reason"], "HEVY_API_KEY is not configured")
        self.assertEqual(len(lift["weekly"]), WEEKS)
        self.assertEqual(lift["records"], [])
        self.assertFalse(lift["e1rm"]["has_data"])
        self.assertFalse(lift["push_pull"]["has_data"])
        self.assertIsNone(lift["weekly"][0]["garmin_sessions"])


def _pmc(today: datetime.date = TODAY, days: int = 60) -> dict:
    series = []
    for i in range(days, -1, -1):
        d = today - datetime.timedelta(days=i)
        ctl = round(40 + (days - i) * 0.5, 1)
        series.append({"date": d.isoformat(), "ctl": ctl, "atl": round(ctl + 5, 1),
                       "tsb": -5.0, "load": 60})
    return {"days": days, "series": series,
            "current": {"ctl": series[-1]["ctl"], "atl": series[-1]["atl"], "tsb": -5.0,
                        "ramp_7d": 3.5},
            "interpretation": {"band": "neutral", "note": "Balanced — building."}}


REPORT = {
    "weeks": 5, "start": "2026-11-02", "end": "2026-12-13", "has_plan": True,
    "activities_ok": True, "longest_gap_days": 2,
    "totals": {"planned_min": 2000, "done_min": 1300, "pct": 65, "weighted_pct": 61,
               "sessions": {"planned": 40, "done": 26, "partial": 2, "missed": 12,
                            "upcoming": 0, "unknown": 0},
               "key": {"planned": 14, "due": 14, "done": 8, "hit_rate_pct": 57}},
    "by_week": [{"week_start": "2026-12-07", "current": True, "pct": 80, "weighted_pct": 75,
                 "planned_min": 400, "done_min": 320,
                 "sessions": {"planned": 8, "done": 6, "missed": 1}}],
    "missed": [{"date": "2026-12-09", "sport": "swim", "title": "Technique swim",
                "minutes": 50, "key": True, "kind": "swim"}],
}


class OverallTests(unittest.TestCase):
    def _overall(self, **overrides) -> dict:
        args = {"activities": ACTIVITIES, "pmc": _pmc(), "report": REPORT,
                "training_load": {"acute_load": 612.4, "chronic_load": 540.0,
                                  "load_ratio": 1.134, "acwr_status": "OPTIMAL",
                                  "as_of": "2026-12-13"},
                "compliance_available": True, "today": TODAY, "weeks": WEEKS}
        args.update(overrides)
        return ss.overall_block(**args)

    def test_fitness_fatigue_form_and_ramp(self) -> None:
        fitness = self._overall()["fitness"]
        self.assertTrue(fitness["has_data"])
        self.assertEqual((fitness["ctl"], fitness["atl"], fitness["tsb"]), (70.0, 75.0, -5.0))
        self.assertEqual(fitness["ramp_7d"], 3.5)
        self.assertEqual(fitness["band"], "neutral")
        self.assertEqual(len(fitness["weekly"]), WEEKS)
        self.assertEqual(fitness["weekly"][-1]["ramp"], 3.5)
        self.assertEqual(fitness["weekly"][-1]["load"], 420)
        self.assertEqual(len(fitness["series"]), 61)
        self.assertEqual(self._overall()["ramp"],
                         {"has_data": True, "ctl_per_week": 3.5, "unit": "ctl_points_per_week"})

    def test_no_copy_with_dashes_leaks_from_the_pmc_note(self) -> None:
        self.assertNotIn("—", json.dumps(self._overall(), ensure_ascii=False))

    def test_a_pmc_error_is_reported_not_raised(self) -> None:
        fitness = self._overall(pmc={"error": "no activity training-load data"})["fitness"]
        self.assertFalse(fitness["has_data"])
        self.assertEqual(fitness["error"], "no activity training-load data")
        self.assertIsNone(fitness["ctl"])
        for junk in (None, "x", 3, {"series": "x"}, {"series": [None, {}]}):
            self.assertFalse(self._overall(pmc=junk)["fitness"]["has_data"])

    def test_adherence_is_summarised_from_the_report(self) -> None:
        adherence = self._overall()["adherence"]
        self.assertTrue(adherence["available"])
        self.assertTrue(adherence["has_data"])
        self.assertEqual((adherence["pct"], adherence["weighted_pct"]), (65, 61))
        self.assertEqual(adherence["sessions_pct"], 68)           # 26 of 38 judged
        self.assertEqual(adherence["sessions"]["missed"], 12)
        self.assertEqual(adherence["key"], {"due": 14, "done": 8, "hit_rate_pct": 57})
        self.assertEqual(adherence["by_week"][0]["week_of"], "2026-12-07")
        self.assertTrue(adherence["by_week"][0]["partial"])
        self.assertEqual(adherence["missed"][0]["title"], "Technique swim")

    def test_adherence_is_absent_when_the_module_is(self) -> None:
        adherence = self._overall(report=None, compliance_available=False)["adherence"]
        self.assertFalse(adherence["available"])
        self.assertFalse(adherence["has_data"])
        self.assertIsNone(adherence["pct"])

    def test_an_unreadable_activity_list_gives_no_percentage(self) -> None:
        adherence = ss.adherence_block({**REPORT, "activities_ok": False})
        self.assertFalse(adherence["has_data"])
        self.assertIsNone(adherence["pct"])
        self.assertIn("could not be read", adherence["reason"])
        failed = ss.adherence_block({"error": "OperationalError: locked", "has_plan": False,
                                     "activities_ok": False})
        self.assertEqual(failed["error"], "OperationalError: locked")

    def test_the_real_compliance_report_shape_is_understood(self) -> None:
        try:
            from app import compliance
        except Exception:  # noqa: BLE001 - another lane's module; optional here
            self.skipTest("app.compliance is not importable")
        sessions = compliance.normalise_plan([
            {"date": "2026-12-08", "discipline": "swim", "title": "Technique swim",
             "duration_min": 50, "intensity": "easy", "is_rest": False},
            {"date": "2026-12-10", "discipline": "run", "title": "Easy run",
             "duration_min": 50, "intensity": "easy", "is_rest": False},
            {"date": "2026-12-11", "discipline": "bike", "title": "Endurance ride",
             "duration_min": 90, "intensity": "easy", "is_rest": False},
        ])
        activities = compliance.normalise_activities(ACTIVITIES)
        report = compliance.build_report(sessions, activities, today=TODAY, weeks=2)
        adherence = ss.adherence_block(report)
        self.assertTrue(adherence["has_data"])
        self.assertEqual(adherence["sessions"]["planned"], 3)
        self.assertEqual(adherence["sessions"]["done"], 3)
        self.assertEqual(adherence["sessions_pct"], 100)
        self.assertEqual(len(adherence["by_week"]), 3)

    def test_garmin_load_sits_beside_the_curves(self) -> None:
        load = self._overall()["load"]
        self.assertEqual((load["acute"], load["chronic"], load["ratio"], load["status"]),
                         (612, 540, 1.13, "OPTIMAL"))
        self.assertFalse(self._overall(training_load=None)["load"]["has_data"])

    def test_weekly_hours_by_sport(self) -> None:
        week = _by_week(self._overall()["weekly"])["2026-12-07"]
        self.assertEqual((week["swim_hours"], week["bike_hours"], week["run_hours"],
                          week["lift_hours"]), (0.83, 3.0, 0.83, 0.75))
        self.assertEqual(week["total_hours"], 5.41)
        self.assertEqual(week["sessions"], 4)
        self.assertEqual(week["load"], 420)


class BuildTests(unittest.TestCase):
    def _build(self, **overrides) -> dict:
        args = {"today": TODAY, "weeks": WEEKS, "activities": ACTIVITIES, "markers": MARKERS,
                "zones": ZONES, "targets": TARGETS, "pmc": _pmc(), "workouts": WORKOUTS,
                "report": REPORT, "compliance_available": True}
        args.update(overrides)
        return ss.build(**args)

    def test_the_payload_has_the_four_sections_and_overall(self) -> None:
        payload = self._build()
        for key in ("overall", "swim", "bike", "run", "lift"):
            self.assertTrue(payload[key]["has_data"], key)
            self.assertIsNone(payload[key].get("error"), key)
        self.assertEqual(payload["weeks"], WEEKS)
        self.assertEqual(len(payload["week_starts"]), WEEKS)
        self.assertEqual(payload["generated_for"], "2026-12-13")
        self.assertTrue(all(s["ok"] for s in payload["sources"].values()))
        json.dumps(payload)

    def test_everything_missing_is_a_full_shape_of_nulls(self) -> None:
        payload = ss.build(today=TODAY, weeks=WEEKS)
        json.dumps(payload)
        for key in ("swim", "bike", "run", "lift"):
            self.assertFalse(payload[key]["has_data"], key)
            self.assertEqual(len(payload[key]["weekly"]), WEEKS, key)
        self.assertFalse(payload["overall"]["has_data"])
        self.assertFalse(payload["overall"]["adherence"]["available"])

    def test_a_failed_source_marks_only_its_own_sections(self) -> None:
        payload = self._build(activities=None,
                              errors={"activities": "GarminConnectConnectionError: 503"})
        for key in ("swim", "bike", "run"):
            self.assertFalse(payload[key]["has_data"], key)
            self.assertEqual(payload[key]["error"], "GarminConnectConnectionError: 503")
        self.assertTrue(payload["lift"]["has_data"])
        self.assertIsNone(payload["lift"]["error"])
        self.assertTrue(payload["run"]["vo2max"]["has_data"])
        self.assertFalse(payload["sources"]["activities"]["ok"])
        self.assertTrue(payload["sources"]["hevy"]["ok"])

    def test_a_bug_in_one_section_costs_only_that_section(self) -> None:
        with patch.object(ss, "swim_section", side_effect=ZeroDivisionError("oops")):
            payload = self._build()
        self.assertFalse(payload["swim"]["has_data"])
        self.assertIn("ZeroDivisionError", payload["swim"]["error"])
        self.assertTrue(payload["run"]["has_data"])
        self.assertTrue(payload["lift"]["has_data"])

    def test_hostile_activity_rows_are_skipped(self) -> None:
        junk = [None, 3, "x", {"sport": "run"}, {"sport": "run", "date": "nope", "km": 5},
                {"sport": "run", "date": "2026-12-10", "km": "ten", "minutes": True},
                {"sport": "run", "date": "2026-12-10", "km": float("nan"), "minutes": 30}]
        payload = self._build(activities=junk)
        week = _by_week(payload["run"]["weekly"])["2026-12-07"]
        self.assertEqual((week["sessions"], week["km"], week["minutes"]), (2, 0.0, 30))
        self.assertIsNone(week["sec_per_km"])
        json.dumps(payload)

    def test_weeks_are_clamped_in_the_payload(self) -> None:
        self.assertEqual(self._build(weeks=500)["weeks"], ss.MAX_WEEKS)
        self.assertEqual(len(self._build(weeks=1)["swim"]["weekly"]), ss.MIN_WEEKS)


def _raw(activity_id: int, date: str, type_key: str, *, distance: float | None = 10000,
         duration: float = 3000, **extra) -> dict:
    return {"activityId": activity_id, "activityName": f"{type_key} {date}",
            # Distinct start hours: two rows at the same minute are one synced session.
            "startTimeLocal": f"{date} {6 + activity_id % 12:02d}:00:00",
            "activityType": {"typeKey": type_key},
            "distance": distance, "duration": duration, **extra}


class _Client:
    def __init__(self, pages: list, fail_from: int | None = None) -> None:
        self.pages, self.fail_from, self.calls = pages, fail_from, []

    def get_activities(self, start: int, limit: int) -> list:
        self.calls.append((start, limit))
        index = start // limit
        if self.fail_from is not None and index >= self.fail_from:
            raise RuntimeError("garmin down")
        return self.pages[index] if index < len(self.pages) else []


class FetchTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = patch("app.db.get_manual_activities", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_raw_record_is_normalised(self) -> None:
        entry = ss.normalise_activity(
            _raw(7, "2026-12-08", "lap_swimming", distance=2000, duration=3000,
                 movingDuration=2280, averageHR=128.4, maxHR=150, activityTrainingLoad=61.7),
            bucket=garmin_source._bucket)
        self.assertEqual((entry["sport"], entry["km"], entry["minutes"], entry["moving_minutes"]),
                         ("swim", 2.0, 50.0, 38.0))
        self.assertEqual((entry["hr_avg"], entry["load"], entry["activity_id"]), (128, 61.7, 7))
        ride = ss.normalise_activity(_raw(8, "2026-12-09", "virtual_ride", distance=None,
                                          avgPower=180.6, normPower=195),
                                     bucket=garmin_source._bucket)
        self.assertEqual((ride["sport"], ride["km"], ride["avg_power_w"], ride["norm_power_w"]),
                         ("bike", None, 180, 195))
        for junk in (None, "x", {}, {"startTimeLocal": "soon"}):
            self.assertIsNone(ss.normalise_activity(junk, bucket=garmin_source._bucket))

    def test_a_stretch_is_not_a_lift(self) -> None:
        entry = ss.normalise_activity(
            {**_raw(9, "2026-12-09", "strength_training"), "activityName": "10 min Stretch"},
            bucket=garmin_source._bucket)
        self.assertEqual(entry["sport"], "mobility")

    def test_paging_continues_until_the_window_is_covered(self) -> None:
        page0 = [_raw(i, "2026-12-10", "running") for i in range(3)]
        page1 = [_raw(10, "2026-11-20", "running"), _raw(11, "2026-11-19", "cycling"),
                 _raw(12, "2026-08-01", "running")]
        client = _Client([page0, page1, [_raw(99, "2026-07-01", "running")]])
        result = ss.fetch_activities(60, today=TODAY, client=client, page_size=3)
        self.assertEqual(client.calls, [(0, 3), (3, 3)])
        self.assertEqual(result["count"], 5)
        self.assertFalse(result["truncated"])
        self.assertEqual(result["period_days"], 60)
        self.assertEqual({a["sport"] for a in result["activities"]}, {"run", "bike"})
        self.assertNotIn("2026-08-01", {a["date"] for a in result["activities"]})

    def test_a_short_page_ends_the_walk(self) -> None:
        client = _Client([[_raw(1, "2026-12-10", "running")]])
        result = ss.fetch_activities(60, today=TODAY, client=client, page_size=100)
        self.assertEqual(client.calls, [(0, 100)])
        self.assertEqual(result["count"], 1)
        # Same row shape as ``garmin_source.get_recent_load``, end time included.
        row = result["activities"][0]
        self.assertEqual(row["start_local"], "2026-12-10 07:00:00")
        self.assertTrue(row["activity_end_local"].startswith("2026-12-10T07:50:00"),
                        row["activity_end_local"])

    def test_the_first_page_failing_raises(self) -> None:
        with self.assertRaises(RuntimeError):
            ss.fetch_activities(60, today=TODAY, client=_Client([], fail_from=0))
        with self.assertRaises(RuntimeError):
            ss.fetch_activities(60, today=TODAY, client=_Client([None]))

    def test_a_later_page_failing_keeps_what_was_read_and_says_so(self) -> None:
        page0 = [_raw(i, "2026-12-10", "running") for i in range(2)]
        result = ss.fetch_activities(60, today=TODAY, client=_Client([page0], fail_from=1),
                                     page_size=2)
        self.assertEqual(result["count"], 2)
        self.assertTrue(result["truncated"])

    def test_running_out_of_pages_is_reported(self) -> None:
        pages = [[_raw(i * 10 + j, "2026-12-10", "walking") for j in range(2)]
                 for i in range(3)]
        result = ss.fetch_activities(60, today=TODAY, client=_Client(pages), page_size=2,
                                     max_pages=3)
        self.assertTrue(result["truncated"])

    def test_with_no_client_the_shared_garmin_history_is_read(self) -> None:
        rows = [_raw(1, "2026-12-10", "running"), _raw(2, "2026-11-01", "cycling"),
                _raw(3, "2026-12-20", "running")]           # after "today": not this window
        client = _Client([])
        with patch.object(garmin_source, "activity_history", create=True,
                          return_value={"activities": rows, "complete": True}) as history, \
                patch.object(garmin_source, "get_client", return_value=client), \
                patch("app.config.local_today", return_value=TODAY):
            result = ss.fetch_activities(60, today=TODAY)
        history.assert_called_once_with(60)
        self.assertEqual(client.calls, [])                  # no second walk of the list
        self.assertEqual([(a["date"], a["sport"]) for a in result["activities"]],
                         [("2026-12-10", "run"), ("2026-11-01", "bike")])
        self.assertFalse(result["truncated"])

    def test_a_short_shared_history_is_reported_as_truncated(self) -> None:
        with patch.object(garmin_source, "activity_history", create=True,
                          return_value={"activities": [_raw(1, "2026-12-10", "running")],
                                        "complete": False}), \
                patch.object(garmin_source, "get_client", return_value=_Client([])), \
                patch("app.config.local_today", return_value=TODAY):
            self.assertTrue(ss.fetch_activities(60, today=TODAY)["truncated"])

    def test_a_pinned_earlier_today_reaches_further_back(self) -> None:
        later = TODAY + datetime.timedelta(days=10)
        with patch.object(garmin_source, "activity_history", create=True,
                          return_value={"activities": [], "complete": True}) as history, \
                patch.object(garmin_source, "get_client", return_value=_Client([])), \
                patch("app.config.local_today", return_value=later):
            ss.fetch_activities(60, today=TODAY)
        history.assert_called_once_with(70)

    def test_the_shared_history_failing_raises(self) -> None:
        for answer in ({"side_effect": RuntimeError("garmin down")},
                       {"return_value": {"activities": None}}, {"return_value": None}):
            with patch.object(garmin_source, "activity_history", create=True, **answer), \
                    patch.object(garmin_source, "get_client", return_value=_Client([])), \
                    patch("app.config.local_today", return_value=TODAY):
                with self.assertRaises(RuntimeError):
                    ss.fetch_activities(60, today=TODAY)

    def test_without_the_shared_read_the_client_is_paged(self) -> None:
        client = _Client([[_raw(1, "2026-12-10", "running")]])
        with patch.object(garmin_source, "activity_history", None, create=True), \
                patch.object(garmin_source, "get_client", return_value=client), \
                patch("app.config.local_today", return_value=TODAY):
            result = ss.fetch_activities(60, today=TODAY)
        self.assertEqual(client.calls, [(0, 100)])
        self.assertEqual(result["count"], 1)

    def test_a_brick_is_split_into_its_legs(self) -> None:
        legs = [{"activity_id": 501, "sport": "bike", "type_key": "cycling", "minutes": 90.0,
                 "km": 45.0, "hr_avg": 140, "hr_max": 160, "avg_power_w": 170},
                {"activity_id": 502, "sport": "run", "type_key": "running", "minutes": 20.0,
                 "km": 4.0, "hr_avg": 155, "hr_max": 170, "avg_power_w": None}]
        client = _Client([[_raw(500, "2026-12-12", "multi_sport", activityTrainingLoad=200)]])
        with patch.object(garmin_source, "_multisport_legs", return_value=legs):
            result = ss.fetch_activities(30, today=TODAY, client=client)
        by_sport = {a["sport"]: a for a in result["activities"]}
        self.assertEqual(set(by_sport), {"bike", "run"})
        self.assertEqual(by_sport["bike"]["km"], 45.0)
        self.assertEqual(by_sport["bike"]["avg_power_w"], 170)
        self.assertEqual(by_sport["run"]["multisport_parent"], 500)

    def test_hand_logged_sessions_are_merged_unless_garmin_has_that_sport_that_day(self) -> None:
        manual = [{"id": 1, "date": "2026-12-10", "sport": "run", "name": "Run", "km": 5.0,
                   "minutes": 30, "hr_avg": None},
                  {"id": 2, "date": "2026-12-11", "sport": "swim", "name": "Pool", "km": 1.0,
                   "minutes": 25, "hr_avg": None}]
        client = _Client([[_raw(1, "2026-12-10", "running")]])
        with patch("app.db.get_manual_activities", return_value=manual):
            result = ss.fetch_activities(30, today=TODAY, client=client)
        self.assertEqual([(a["date"], a["sport"], bool(a.get("manual")))
                          for a in result["activities"]],
                         [("2026-12-11", "swim", True), ("2026-12-10", "run", False)])


class CollectTests(unittest.TestCase):
    def setUp(self) -> None:
        ss.clear_cache()
        self.addCleanup(ss.clear_cache)
        self.readers = {
            "_read_activities": {"activities": ACTIVITIES, "period_days": 42,
                                 "truncated": False},
            "_read_markers": MARKERS,
            "_read_zones": ZONES,
            "_read_pmc": _pmc(),
            "_read_training_load": {"acute_load": 600, "chronic_load": 500},
            "_read_hevy": {"connected": True, "reason": None, "workouts": WORKOUTS},
            "_read_targets": TARGETS,
        }
        self.mocks = {}
        for name, value in self.readers.items():
            patcher = patch.object(ss, name, return_value=value)
            self.mocks[name] = patcher.start()
            self.addCleanup(patcher.stop)
        compliance = patch.object(ss, "_read_compliance", return_value=(REPORT, True))
        self.mocks["_read_compliance"] = compliance.start()
        self.addCleanup(compliance.stop)

    def test_collect_builds_from_every_source(self) -> None:
        payload = ss.collect(WEEKS, today=TODAY)
        for key in ("overall", "swim", "bike", "run", "lift"):
            self.assertTrue(payload[key]["has_data"], key)
        self.assertEqual(payload["overall"]["adherence"]["pct"], 65)
        self.assertFalse(payload["activities_truncated"])
        # The adherence report is given the activity list already read.
        weeks, today, load = self.mocks["_read_compliance"].call_args.args
        self.assertEqual((weeks, today), (WEEKS, TODAY))
        self.assertIs(load["activities"], ACTIVITIES)

    def test_garmin_down_leaves_the_lift_section_standing(self) -> None:
        for name in ("_read_activities", "_read_markers", "_read_zones", "_read_pmc",
                     "_read_training_load"):
            self.mocks[name].side_effect = RuntimeError("garmin down")
        payload = ss.collect(WEEKS, today=TODAY)
        self.assertTrue(payload["lift"]["has_data"])
        for key in ("swim", "bike", "run"):
            self.assertFalse(payload[key]["has_data"])
            self.assertIn("garmin down", payload[key]["error"])
        self.assertIn("garmin down", payload["overall"]["fitness"]["error"])
        self.assertFalse(payload["sources"]["pmc"]["ok"])
        self.assertTrue(payload["sources"]["hevy"]["ok"])
        self.assertIsNone(self.mocks["_read_compliance"].call_args.args[2])
        json.dumps(payload)

    def test_hevy_down_leaves_the_endurance_sections_standing(self) -> None:
        self.mocks["_read_hevy"].side_effect = RuntimeError("hevy down")
        payload = ss.collect(WEEKS, today=TODAY)
        self.assertTrue(payload["run"]["has_data"])
        self.assertFalse(payload["lift"]["has_data"])
        self.assertIn("hevy down", payload["lift"]["error"])

    def test_a_compliance_crash_is_contained(self) -> None:
        self.mocks["_read_compliance"].side_effect = ValueError("bad plan row")
        payload = ss.collect(WEEKS, today=TODAY)
        self.assertFalse(payload["overall"]["adherence"]["has_data"])
        self.assertIn("bad plan row", payload["overall"]["adherence"]["error"])
        self.assertTrue(payload["swim"]["has_data"])

    def test_a_good_answer_is_cached_and_a_degraded_one_is_not(self) -> None:
        with patch("app.config.local_today", return_value=TODAY):
            first = ss.get(WEEKS)
            self.assertIs(ss.get(WEEKS), first)
            self.assertEqual(self.mocks["_read_markers"].call_count, 1)
            self.assertIsNot(ss.get(WEEKS, refresh=True), first)
            ss.clear_cache()
            self.mocks["_read_markers"].side_effect = RuntimeError("garmin down")
            degraded = ss.get(WEEKS)
            self.assertFalse(degraded["sources"]["markers"]["ok"])
            self.mocks["_read_markers"].side_effect = None
            self.assertTrue(ss.get(WEEKS)["sources"]["markers"]["ok"])


class _Garmin:
    """A stand-in Garmin client with twelve weeks of training and no network."""

    def __init__(self, today: datetime.date) -> None:
        self.rows = []
        for back in range(0, 84):
            day = (today - datetime.timedelta(days=back)).isoformat()
            kind = ("running", "cycling", "lap_swimming", "strength_training")[back % 4]
            self.rows.append({
                "activityId": 1000 + back, "activityName": f"{kind} {day}",
                "startTimeLocal": f"{day} 06:30:00", "activityType": {"typeKey": kind},
                "distance": {"running": 10000.0, "cycling": 40000.0,
                             "lap_swimming": 2000.0}.get(kind),
                "duration": 3000.0, "movingDuration": 2400.0 if kind == "lap_swimming" else 3000.0,
                "averageHR": 140.0, "maxHR": 165.0, "activityTrainingLoad": 80.0,
                **({"avgPower": 170.0, "normPower": 182.0} if kind == "cycling" else {}),
            })

    def get_activities(self, start: int = 0, limit: int = 20) -> list:
        return self.rows[start:start + limit]

    def get_max_metrics(self, day: str) -> list:
        return [{"generic": {"vo2MaxPreciseValue": 55.4, "calendarDate": day},
                 "cycling": {"vo2MaxPreciseValue": 52.1}}]

    def get_cycling_ftp(self) -> dict:
        return {"functionalThresholdPower": 232}

    def get_race_predictions(self) -> dict:
        return {"time5K": 1198, "time10K": 2490, "timeHalfMarathon": 5530,
                "timeMarathon": 11700}

    def get_training_status(self, day: str) -> dict:
        return {"mostRecentTrainingStatus": {"latestTrainingStatusData": {"1": {
            "calendarDate": day, "acuteTrainingLoadDTO": {
                "dailyTrainingLoadAcute": 560, "dailyTrainingLoadChronic": 520,
                "dailyAcuteChronicWorkloadRatio": 1.08, "acwrStatus": "OPTIMAL"}}}}}

    def connectapi(self, path: str) -> list:
        return [{"sport": "DEFAULT", "zone1Floor": 98, "zone2Floor": 117, "zone3Floor": 137,
                 "zone4Floor": 156, "zone5Floor": 176, "maxHeartRateUsed": 195,
                 "restingHeartRateUsed": 46, "lactateThresholdHeartRateUsed": 172}]

    def get_lactate_threshold(self) -> dict:
        return {"speed_and_heart_rate": {"heartRate": 172, "speed": 0.3704}}


class EndToEndTests(unittest.TestCase):
    """``collect`` through the real Garmin-reading modules, with a fake client."""

    def setUp(self) -> None:
        ss.clear_cache()
        self.addCleanup(ss.clear_cache)
        old_path, old_local = db._DB_PATH, db._local
        tmp = tempfile.TemporaryDirectory()
        db._DB_PATH = pathlib.Path(tmp.name) / "stats.db"
        db._local = threading.local()

        def restore() -> None:
            conn = getattr(db._local, "conn", None)
            if conn is not None:
                conn.close()
            db._DB_PATH, db._local = old_path, old_local
            tmp.cleanup()
        self.addCleanup(restore)
        old_zones = dict(zones._CACHE)
        zones._CACHE.update({"data": None, "ts": 0.0})
        self.addCleanup(lambda: zones._CACHE.update(old_zones))
        for patcher in (
            patch.object(garmin_source, "get_client", return_value=_Garmin(TODAY)),
            patch("app.config.local_today", return_value=TODAY),
            patch.object(garmin_source, "_today", return_value=TODAY.isoformat()),
            patch.object(hevy_connector, "status", return_value={"connected": True}),
            patch.object(hevy_connector, "all_workouts", return_value=WORKOUTS),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_twelve_weeks_from_the_real_readers(self) -> None:
        payload = ss.collect(12)
        json.dumps(payload)
        self.assertTrue(all(s["ok"] for s in payload["sources"].values()), payload["sources"])
        self.assertEqual(payload["weeks"], 12)
        # 84 days of one session a day is 21 of each sport.
        self.assertEqual(payload["run"]["totals"]["sessions"]
                         + payload["bike"]["totals"]["sessions"]
                         + payload["swim"]["totals"]["sessions"]
                         + sum(w["garmin_sessions"] for w in payload["lift"]["weekly"]), 84)
        self.assertFalse(payload["activities_truncated"])
        self.assertEqual(payload["run"]["pace_trend"]["latest_label"], "5:00")
        self.assertEqual(payload["swim"]["pace_trend"]["latest_label"], "2:00")
        self.assertEqual(payload["bike"]["weekly"][-1]["avg_power_w"], 170)
        self.assertEqual(payload["bike"]["ftp"]["watts"], 232)
        self.assertEqual(payload["run"]["vo2max"]["value"], 55.4)
        self.assertEqual(payload["bike"]["vo2max"]["value"], 52.1)
        self.assertEqual(payload["run"]["race_predictions"]["items"][2]["label"], "1:32:10")
        self.assertEqual(payload["run"]["threshold"]["pace_label"], "4:30")
        self.assertEqual(payload["run"]["threshold"]["hr_bpm"], 172)
        fitness = payload["overall"]["fitness"]
        self.assertTrue(fitness["has_data"])
        self.assertEqual(len(fitness["weekly"]), 12)
        self.assertIsNotNone(fitness["ramp_7d"])
        self.assertEqual(payload["overall"]["load"]["acute"], 560)
        self.assertTrue(payload["lift"]["has_data"])
        # No plan is stored in this empty database, so adherence has nothing to judge.
        adherence = payload["overall"]["adherence"]
        self.assertFalse(adherence["has_data"])
        self.assertIsNone(adherence["pct"])


class ComplianceAdapterTests(unittest.TestCase):
    def test_the_report_is_asked_for_the_weeks_the_activity_window_covers(self) -> None:
        calls = []

        def report(weeks, today, *, load=None):
            calls.append((weeks, today, load))
            return REPORT

        fake = types.SimpleNamespace(report=report, MAX_WEEKS=6)
        with patch.dict(sys.modules, {"app.compliance": fake}):
            load = {"activities": ACTIVITIES, "period_days": 84}
            self.assertEqual(ss._read_compliance(12, TODAY, load), (REPORT, True))
            self.assertEqual(ss._read_compliance(4, TODAY, None), (REPORT, True))
        self.assertEqual(calls[0], (6, TODAY, load))
        # Four chart weeks are three full weeks plus this one.
        self.assertEqual(calls[1], (3, TODAY, None))

    def test_no_module_means_no_adherence_block(self) -> None:
        with patch.object(ss.importlib, "import_module", side_effect=ImportError("nope")):
            self.assertEqual(ss._read_compliance(12, TODAY, None), (None, False))
        with patch.dict(sys.modules, {"app.compliance": types.SimpleNamespace()}):
            self.assertEqual(ss._read_compliance(12, TODAY, None), (None, False))


class RouteTests(unittest.TestCase):
    def setUp(self) -> None:
        ss.clear_cache()
        self.addCleanup(ss.clear_cache)
        app = FastAPI()
        app.include_router(routes_stats.router)
        self.client = TestClient(app)

    def test_the_route_returns_the_payload(self) -> None:
        payload = ss.build(today=TODAY, weeks=WEEKS, activities=ACTIVITIES, workouts=WORKOUTS)
        with patch.object(ss, "collect", return_value=payload) as collect:
            response = self.client.get(f"/api/stats/sports?weeks={WEEKS}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(collect.call_args.args, (WEEKS,))
        body = response.json()
        self.assertEqual(set(body) & {"overall", "swim", "bike", "run", "lift"},
                         {"overall", "swim", "bike", "run", "lift"})

    def test_weeks_default_and_clamp(self) -> None:
        payload = ss.build(today=TODAY, weeks=12)
        with patch.object(ss, "collect", return_value=payload) as collect:
            self.client.get("/api/stats/sports")
            self.assertEqual(collect.call_args.args, (12,))
            ss.clear_cache()
            self.client.get("/api/stats/sports?weeks=9999")
            self.assertEqual(collect.call_args.args, (ss.MAX_WEEKS,))

    def test_a_non_numeric_weeks_is_a_422_not_a_500(self) -> None:
        self.assertEqual(self.client.get("/api/stats/sports?weeks=lots").status_code, 422)

    def test_an_unexpected_failure_is_a_json_error(self) -> None:
        with patch.object(ss, "collect", side_effect=RuntimeError("boom")):
            response = self.client.get("/api/stats/sports")
        self.assertEqual(response.status_code, 500)
        self.assertIn("boom", response.json()["error"])

    def test_every_source_failing_still_answers_200(self) -> None:
        names = ("_read_activities", "_read_markers", "_read_zones", "_read_pmc",
                 "_read_training_load", "_read_hevy", "_read_targets", "_read_compliance")
        patchers = [patch.object(ss, name, side_effect=RuntimeError("down")) for name in names]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        with patch("app.config.local_today", return_value=TODAY):
            response = self.client.get(f"/api/stats/sports?weeks={WEEKS}")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        for key in ("swim", "bike", "run", "lift"):
            self.assertFalse(body[key]["has_data"])
            self.assertEqual(len(body[key]["weekly"]), WEEKS)
        self.assertFalse(body["overall"]["has_data"])


if __name__ == "__main__":
    unittest.main()
