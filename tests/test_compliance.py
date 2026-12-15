"""Plan adherence: planned against done, with no network anywhere.

The pure tests build plan rows and activity lists by hand. The stored-plan
tests write a real 70.3 week into a throwaway database and hand the activity
list in, so nothing here reaches Garmin.
"""
from __future__ import annotations

import datetime
import json
import pathlib
import tempfile
import threading
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import compliance as cp
from app import coaching_contract, db, garmin_source, routes_compliance

D = datetime.date
MONDAY = D(2026, 12, 7)
TODAY = D(2026, 12, 10)                   # a Thursday


def _iso(day: datetime.date, offset: int = 0) -> str:
    return (day + datetime.timedelta(days=offset)).isoformat()


def _day(date: str, discipline: str, title: str, minutes: int, intensity: str = "Z2",
         **extra) -> dict:
    return {"date": date, "discipline": discipline, "title": title,
            "duration_min": minutes, "intensity": intensity, "is_rest": False,
            "phase": "base", "structure": {}, **extra}


def _lift(date: str, minutes: int = 45, **extra) -> dict:
    return {"date": date, "discipline": "strength", "title": "Full Body A",
            "duration_min": minutes, "slot": "full", **extra}


def _act(date: str, sport: str, minutes: float = 50, km: float | None = None, **extra) -> dict:
    return {"date": date, "sport": sport, "minutes": minutes, "km": km,
            "name": f"{sport} {date}", "activity_id": abs(hash((date, sport, minutes))) % 10**7,
            "start_local": f"{date}T07:00:00", **extra}


def _week_plan(monday: datetime.date) -> tuple[list[dict], list[dict]]:
    """One base week of the 70.3 block: three swims, a ride, a run, the long
    ride and the long run, with lifts on the swim days."""
    days = [
        _day(_iso(monday, 0), "swim", "Swim — technique", 50),
        _day(_iso(monday, 1), "bike", "Bike — sweet spot", 60, "threshold"),
        _day(_iso(monday, 2), "swim", "Swim — CSS intervals", 55, "threshold"),
        _day(_iso(monday, 3), "run", "Run — tempo", 50, "tempo"),
        _day(_iso(monday, 4), "swim", "Swim — endurance", 50),
        _day(_iso(monday, 5), "bike", "Long ride — 130 min", 130),
        _day(_iso(monday, 6), "run", "Long run — 13 km", 79, "long"),
    ]
    lifts = [_lift(_iso(monday, offset)) for offset in (0, 2, 4)]
    return days, lifts


def _full_week_done(monday: datetime.date, *, skip: tuple[int, ...] = ()) -> list[dict]:
    """Every session of ``_week_plan`` recorded, except the weekday offsets in ``skip``."""
    rows = [
        (0, "swim", 50, 2.0), (1, "bike", 60, 30.0), (2, "swim", 55, 2.2),
        (3, "run", 50, 10.0), (4, "swim", 50, 2.0), (5, "bike", 130, 60.0),
        (6, "run", 79, 13.0),
    ]
    out = [_act(_iso(monday, offset), sport, minutes, km)
           for offset, sport, minutes, km in rows if offset not in skip]
    out += [_act(_iso(monday, offset), "strength", 45) for offset in (0, 2, 4)]
    return out


def _results(days=None, activities=None, *, extras=None, lifts=None, today=TODAY, **kw):
    sessions = cp.normalise_plan(days, extras, lifts)
    return cp.match(sessions, cp.normalise_activities(activities), today=today, **kw)


class NormalisePlanTests(unittest.TestCase):
    def test_rest_days_the_race_and_undated_rows_are_not_sessions(self) -> None:
        sessions = cp.normalise_plan([
            _day("2026-12-07", "rest", "Rest", 0, is_rest=True),
            _day("2027-05-30", "race", "RACE DAY", 300, "race"),
            _day("", "swim", "Swim", 50),
            _day("not a date", "run", "Run", 40),
            "nonsense", None,
            _day("2026-12-08", "swim", "Swim — technique", 50),
        ])
        self.assertEqual([s["date"] for s in sessions], ["2026-12-08"])

    def test_the_key_sessions_are_swims_long_rides_long_runs_and_bricks(self) -> None:
        days, _ = _week_plan(MONDAY)
        days.append(_day("2026-12-19", "brick", "Long ride + brick — 180 min", 195,
                         "race-specific", structure={"run": "15 min run off the bike @ easy"}))
        by_title = {s["title"]: s for s in cp.normalise_plan(days)}
        self.assertEqual(by_title["Swim — technique"]["kind"], "swim")
        self.assertEqual(by_title["Long ride — 130 min"]["kind"], "long_ride")
        self.assertEqual(by_title["Long run — 13 km"]["kind"], "long_run")
        self.assertEqual(by_title["Long ride + brick — 180 min"]["kind"], "brick")
        self.assertTrue(by_title["Swim — CSS intervals"]["key_session"])
        self.assertFalse(by_title["Bike — sweet spot"]["key_session"])
        self.assertFalse(by_title["Run — tempo"]["key_session"])
        # Key sessions count double.
        self.assertEqual(by_title["Swim — endurance"]["weight"], cp.KEY_WEIGHT)
        self.assertEqual(by_title["Run — tempo"]["weight"], cp.SESSION_WEIGHT)

    def test_a_brick_is_split_into_its_ride_and_its_run(self) -> None:
        brick = cp.normalise_plan([_day(
            "2026-12-19", "brick", "Long ride + brick — 180 min", 195,
            structure={"main": "150 min Z2", "run": "15 min run off the bike @ 5:10/km"})])[0]
        self.assertEqual(brick["parts"], {"bike": 180.0, "run": 15.0})

    def test_lifts_come_from_the_strength_rows_and_count_for_less(self) -> None:
        sessions = cp.normalise_plan([], None, [_lift("2026-12-07")])
        self.assertEqual(sessions[0]["sport"], "lift")
        self.assertEqual(sessions[0]["weight"], cp.LIFT_WEIGHT)
        self.assertFalse(sessions[0]["key_session"])

    def test_a_lift_the_plan_marks_skip_is_not_a_session(self) -> None:
        sessions = cp.normalise_plan([], None, [
            _lift("2027-05-29", effort_level="skip"), _lift("2027-05-24", effort_level="light")])
        self.assertEqual([s["date"] for s in sessions], ["2027-05-24"])

    def test_two_extra_sessions_on_one_day_stay_separate(self) -> None:
        extras = [{**_day("2026-12-08", "bike", "Commute out", 25), "id": 11},
                  {**_day("2026-12-08", "bike", "Commute home", 25), "id": 12}]
        keys = [s["key"] for s in cp.normalise_plan([], extras)]
        self.assertEqual(sorted(keys), ["extra:11", "extra:12"])

    def test_activities_keep_only_what_can_complete_a_session(self) -> None:
        activities = cp.normalise_activities([
            _act("2026-12-08", "strength", 45), _act("2026-12-08", "mobility", 20),
            _act("2026-12-08", "other", 30), {"sport": "run", "minutes": 30},
            _act("2026-12-08", "run", "many"), "nonsense",
        ])
        self.assertEqual([a["sport"] for a in activities], ["lift", "other", "run"])
        self.assertEqual(activities[2]["minutes"], 0.0)


class MatchTests(unittest.TestCase):
    def _status(self, days, activities, **kw) -> list[str]:
        return [r["status"] for r in _results(days, activities, **kw)]

    def test_the_same_sport_on_the_same_day_is_done(self) -> None:
        result = _results([_day("2026-12-08", "swim", "Swim", 50)],
                          [_act("2026-12-08", "swim", 48)])[0]
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["done_min"], 48)
        self.assertEqual(result["done_on"], ["2026-12-08"])

    def test_a_session_done_a_day_late_or_early_still_counts(self) -> None:
        late = _results([_day("2026-12-07", "swim", "Swim", 50)],
                        [_act("2026-12-08", "swim")])[0]
        early = _results([_day("2026-12-09", "swim", "Swim", 50)],
                         [_act("2026-12-08", "swim")])[0]
        self.assertEqual((late["status"], late["done_on"]), ("done", ["2026-12-08"]))
        self.assertEqual(early["status"], "done")

    def test_two_days_late_is_missed(self) -> None:
        self.assertEqual(self._status([_day("2026-12-06", "swim", "Swim", 50)],
                                      [_act("2026-12-08", "swim")]), ["missed"])

    def test_a_different_sport_completes_nothing(self) -> None:
        self.assertEqual(self._status([_day("2026-12-08", "swim", "Swim", 50)],
                                      [_act("2026-12-08", "run")]), ["missed"])

    def test_one_activity_completes_only_one_session(self) -> None:
        days = [_day("2026-12-07", "swim", "Swim A", 50), _day("2026-12-08", "swim", "Swim B", 50)]
        self.assertEqual(self._status(days, [_act("2026-12-08", "swim")]), ["missed", "done"])

    def test_the_matching_completes_as_many_sessions_as_it_can(self) -> None:
        # Tuesday's swim is taken on the day by Tuesday's session. Monday's can
        # only use that same swim, so Tuesday's moves to Wednesday's recording.
        days = [_day("2026-12-07", "swim", "Swim A", 50), _day("2026-12-08", "swim", "Swim B", 50)]
        activities = [_act("2026-12-08", "swim"), _act("2026-12-09", "swim")]
        self.assertEqual(self._status(days, activities), ["done", "done"])

    def test_a_long_ride_is_completed_by_the_long_ride_not_the_commute(self) -> None:
        extras = [{**_day("2026-12-05", "bike", "Commute", 20), "id": 3}]
        results = _results([_day("2026-12-05", "bike", "Long ride — 130 min", 130)],
                           [_act("2026-12-05", "bike", 128, 55.0)], extras=extras)
        by_title = {r["title"]: r["status"] for r in results}
        self.assertEqual(by_title, {"Long ride — 130 min": "done", "Commute": "missed"})

    def test_a_brick_needs_both_legs(self) -> None:
        brick = [_day("2026-12-05", "brick", "Long ride + brick", 195,
                      structure={"run": "15 min run off the bike"})]
        ride_only = _results(brick, [_act("2026-12-05", "bike", 180)])[0]
        both = _results(brick, [_act("2026-12-05", "bike", 180), _act("2026-12-05", "run", 15)])[0]
        self.assertEqual(ride_only["status"], "partial")
        self.assertIsNone(ride_only["parts"]["run"])
        self.assertEqual(both["status"], "done")
        self.assertEqual(both["done_min"], 195)

    def test_under_half_the_planned_time_is_partial(self) -> None:
        self.assertEqual(self._status([_day("2026-12-05", "bike", "Long ride", 130)],
                                      [_act("2026-12-05", "bike", 50)]), ["partial"])

    def test_a_recording_under_ten_minutes_completes_nothing(self) -> None:
        self.assertEqual(self._status([_day("2026-12-08", "run", "Run", 40)],
                                      [_act("2026-12-08", "run", 4)]), ["missed"])

    def test_todays_and_later_sessions_are_planned_not_missed(self) -> None:
        days = [_day(_iso(TODAY), "run", "Run", 50), _day(_iso(TODAY, 1), "swim", "Swim", 50)]
        self.assertEqual(self._status(days, []), ["planned", "planned"])

    def test_nothing_is_called_missed_when_activities_could_not_be_read(self) -> None:
        self.assertEqual(self._status([_day("2026-12-08", "swim", "Swim", 50)], [],
                                      activities_ok=False), ["unknown"])

    def test_days_before_the_activity_list_reaches_are_unknown(self) -> None:
        days = [_day("2026-11-10", "swim", "Old swim", 50), _day("2026-12-08", "swim", "Swim", 50)]
        self.assertEqual(self._status(days, [], known_from=D(2026, 11, 20)),
                         ["unknown", "missed"])

    def test_a_strength_recording_completes_a_lift_and_only_a_lift(self) -> None:
        results = _results([_day("2026-12-07", "swim", "Swim", 50)],
                           [_act("2026-12-07", "strength", 45)], lifts=[_lift("2026-12-07")])
        self.assertEqual({r["sport"]: r["status"] for r in results},
                         {"swim": "missed", "lift": "done"})

    def test_an_optional_recovery_spin_never_takes_a_planned_ride(self) -> None:
        days = [_day("2026-12-08", "recovery", "Recovery spin", 30, "Z1")]
        extras = [{**_day("2026-12-08", "bike", "Bike — sweet spot", 60), "id": 5}]
        results = _results(days, [_act("2026-12-08", "bike", 60)], extras=extras)
        by_title = {r["title"]: r["status"] for r in results}
        self.assertEqual(by_title["Bike — sweet spot"], "done")
        self.assertEqual(by_title["Recovery spin"], "missed")

    def test_hostile_rows_do_not_raise(self) -> None:
        sessions = cp.normalise_plan([{"date": "2026-12-08", "discipline": None},
                                      {"date": "2026-12-08", "discipline": "swim",
                                       "duration_min": "long", "structure": "x"}])
        results = cp.match(sessions, cp.normalise_activities([{"date": "2026-12-08"}]),
                           today=TODAY)
        self.assertEqual(len(results), 1)


class ReportTests(unittest.TestCase):
    """Four full weeks plus this one, with seven swims skipped: the pattern the
    coach never noticed."""

    @classmethod
    def setUpClass(cls) -> None:
        days: list[dict] = []
        lifts: list[dict] = []
        activities: list[dict] = []
        # Swims skipped per week, by weekday offset.
        skipped = {-4: (0, 4), -3: (2,), -2: (0, 2), -1: (4,), 0: (0,)}
        for week, skip in skipped.items():
            monday = MONDAY + datetime.timedelta(weeks=week)
            week_days, week_lifts = _week_plan(monday)
            days += week_days
            lifts += week_lifts
            activities += [a for a in _full_week_done(monday, skip=skip)
                           if a["date"] <= TODAY.isoformat()]
        # Today's run (Thursday) is still to come.
        activities = [a for a in activities
                      if not (a["date"] == TODAY.isoformat() and a["sport"] == "run")]
        cls.sessions = cp.normalise_plan(days, None, lifts)
        cls.activities = cp.normalise_activities(activities)
        cls.report = cp.build_report(cls.sessions, cls.activities, today=TODAY, weeks=4)

    def test_the_window_is_four_full_weeks_plus_this_one(self) -> None:
        self.assertEqual(self.report["start"], "2026-11-09")
        self.assertEqual(self.report["end"], TODAY.isoformat())
        self.assertEqual(len(self.report["by_week"]), 5)
        self.assertEqual([w["current"] for w in self.report["by_week"]],
                         [False, False, False, False, True])
        self.assertTrue(self.report["has_plan"])
        self.assertTrue(self.report["activities_ok"])

    def test_the_missed_swims_are_counted_and_dated(self) -> None:
        swims = self.report["totals"]["sessions_by_sport"]["swim"]
        # Fourteen swims have come due (three a week for four weeks, two this week).
        self.assertEqual(swims, {"planned": 14, "done": 7, "missed": 7})
        missed = self.report["missed_key"]
        self.assertEqual(len(missed), 7)
        self.assertTrue(all(m["sport"] == "swim" and m["key"] for m in missed))
        self.assertEqual(missed[0]["date"], "2026-12-07")           # newest first
        self.assertIn("2026-11-09", [m["date"] for m in missed])

    def test_only_sessions_that_have_come_due_are_scored(self) -> None:
        totals = self.report["totals"]["sessions"]
        # Four full weeks of ten sessions, plus Mon to Wed of this week (five).
        self.assertEqual(totals["planned"], 45)
        self.assertEqual(totals["missed"], 7)
        self.assertEqual(totals["done"], 38)
        self.assertEqual(totals["upcoming"], 0)

    def test_this_week_still_lists_what_is_to_come(self) -> None:
        current = self.report["by_week"][-1]
        self.assertEqual(current["week_start"], MONDAY.isoformat())
        self.assertEqual(current["sessions"]["planned"], 10)
        self.assertEqual(current["sessions"]["upcoming"], 5)
        self.assertEqual(current["sessions"]["missed"], 1)

    def test_key_sessions_weigh_more_than_a_plain_count(self) -> None:
        totals = self.report["totals"]
        plain = round(100 * totals["sessions"]["done"] / totals["sessions"]["planned"])
        # Every miss was a key session, so the weighted figure is lower.
        self.assertLess(totals["weighted_pct"], plain)
        # Key sessions due: 14 swims, 4 long rides, 4 long runs.
        self.assertEqual(totals["key"]["due"], 22)
        self.assertEqual(totals["key"]["done"], 15)
        self.assertEqual(totals["key"]["hit_rate_pct"], 68)

    def test_minutes_are_reported_per_sport(self) -> None:
        minutes = self.report["totals"]["minutes_by_sport"]
        self.assertEqual(set(minutes), {"swim", "bike", "run", "lift"})
        self.assertLess(minutes["swim"]["done_min"], minutes["swim"]["planned_min"])
        self.assertEqual(minutes["bike"]["done_min"], minutes["bike"]["planned_min"])
        self.assertEqual(self.report["totals"]["done_min"],
                         sum(row["done_min"] for row in minutes.values()))

    def test_the_longest_gap_without_training_is_reported(self) -> None:
        sessions = cp.normalise_plan([_day("2026-11-20", "swim", "Swim", 50)])
        activities = cp.normalise_activities(
            [_act("2026-11-10", "run"), _act("2026-11-16", "run"), _act("2026-12-09", "run")])
        report = cp.build_report(sessions, activities, today=TODAY, weeks=4)
        self.assertEqual(report["longest_gap_days"], 22)          # 17 Nov to 8 Dec

    def test_weeks_are_held_between_one_and_the_maximum(self) -> None:
        self.assertEqual(cp.build_report([], [], today=TODAY, weeks=0)["weeks"], 1)
        self.assertEqual(cp.build_report([], [], today=TODAY, weeks=99)["weeks"], cp.MAX_WEEKS)

    def test_without_a_plan_there_is_nothing_to_score(self) -> None:
        report = cp.build_report([], self.activities, today=TODAY, weeks=4)
        self.assertFalse(report["has_plan"])
        self.assertIsNone(report["totals"]["pct"])
        self.assertIsNone(report["totals"]["weighted_pct"])
        self.assertEqual(report["missed"], [])

    def test_an_unreadable_activity_list_misses_nothing(self) -> None:
        report = cp.build_report(self.sessions, [], today=TODAY, weeks=4, activities_ok=False)
        self.assertEqual(report["totals"]["sessions"]["missed"], 0)
        self.assertEqual(report["missed"], [])
        self.assertIsNone(report["longest_gap_days"])
        self.assertFalse(report["activities_ok"])

    def test_the_report_is_json(self) -> None:
        json.dumps(self.report)


class WeekViewTests(unittest.TestCase):
    def _week(self, activities, *, today=TODAY, week_start=MONDAY, extra_days=(), **kw):
        days, lifts = _week_plan(MONDAY)
        sessions = cp.normalise_plan([*days, *extra_days], None, lifts)
        return cp.build_week(sessions, cp.normalise_activities(activities),
                             week_start=week_start, today=today, **kw)

    def _cells(self, week: dict) -> dict[str, list]:
        return {row["sport"]: row["cells"] for row in week["by_sport"]}

    def test_four_sports_seven_cells_monday_first(self) -> None:
        week = self._week([])
        self.assertEqual([row["sport"] for row in week["by_sport"]],
                         ["swim", "bike", "run", "lift"])
        self.assertTrue(all(len(row["cells"]) == 7 for row in week["by_sport"]))
        self.assertEqual(week["days"][0], MONDAY.isoformat())
        self.assertEqual(week["day_labels"], ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"])
        self.assertEqual((week["week_start"], week["week_end"]), ("2026-12-07", "2026-12-13"))
        self.assertTrue(week["is_current"])

    def test_cells_are_done_missed_planned_or_empty(self) -> None:
        # Monday's swim and lift skipped; Tuesday's ride and Wednesday's swim done.
        week = self._week([_act("2026-12-08", "bike", 60), _act("2026-12-09", "swim", 55),
                           _act("2026-12-09", "strength", 45)])
        cells = self._cells(week)
        self.assertEqual(cells["swim"], ["missed", None, "done", None, "planned", None, None])
        self.assertEqual(cells["bike"], [None, "done", None, None, None, "planned", None])
        self.assertEqual(cells["run"], [None, None, None, "planned", None, None, "planned"])
        self.assertEqual(cells["lift"], ["missed", None, "done", None, "planned", None, None])

    def test_session_counts_and_minutes(self) -> None:
        week = self._week([_act("2026-12-08", "bike", 60), _act("2026-12-09", "swim", 55),
                           _act("2026-12-09", "strength", 45)])
        self.assertEqual(week["sessions"], {"done": 3, "missed": 2, "planned": 10,
                                            "partial": 0, "upcoming": 5})
        self.assertEqual(week["minutes"]["done"], 160)
        self.assertEqual(week["minutes"]["planned"], 50 + 60 + 55 + 50 + 50 + 130 + 79 + 135)
        self.assertEqual(week["minutes"]["pct"], round(100 * 160 / 609))
        self.assertEqual(len(week["missed"]), 2)

    def test_hours_by_sport_include_the_lifts(self) -> None:
        week = self._week([_act("2026-12-09", "strength", 45), _act("2026-12-08", "bike", 60)])
        hours = week["hours_by_sport"]
        self.assertEqual(set(hours), {"swim", "bike", "run", "lift"})
        self.assertEqual(hours["lift"], {"done_h": 0.8, "planned_h": 2.2})
        self.assertEqual(hours["bike"], {"done_h": 1.0, "planned_h": 3.2})

    def test_a_session_done_a_day_late_fills_the_day_it_was_done(self) -> None:
        week = self._week([_act("2026-12-08", "swim", 50)])       # Monday's swim on Tuesday
        self.assertEqual(self._cells(week)["swim"][:3], [None, "done", "missed"])
        # Monday's swim is not among the misses: Monday's lift, Tuesday's ride,
        # Wednesday's swim and Wednesday's lift are.
        self.assertEqual(week["sessions"]["missed"], 4)
        self.assertNotIn("2026-12-07", [m["date"] for m in week["missed"] if m["sport"] == "swim"])

    def test_a_brick_marks_both_the_ride_and_the_run(self) -> None:
        brick = _day("2026-12-12", "brick", "Long ride + brick", 150,
                     structure={"run": "20 min run off the bike"})
        days, lifts = _week_plan(MONDAY)
        days = [d for d in days if d["date"] != "2026-12-12"] + [brick]
        sessions = cp.normalise_plan(days, None, lifts)
        week = cp.build_week(sessions, [], week_start=MONDAY, today=TODAY)
        cells = self._cells(week)
        self.assertEqual(cells["bike"][5], "planned")
        self.assertEqual(cells["run"][5], "planned")
        self.assertEqual(week["hours_by_sport"]["bike"]["planned_h"], round((60 + 130) / 60, 1))

    def test_a_past_week_with_nothing_done_is_all_missed(self) -> None:
        week = self._week([_act("2026-12-01", "run")], today=D(2026, 12, 20))
        self.assertFalse(week["is_current"])
        self.assertEqual(week["sessions"]["missed"], 10)
        self.assertEqual(self._cells(week)["swim"],
                         ["missed", None, "missed", None, "missed", None, None])

    def test_a_week_still_to_come_is_all_planned(self) -> None:
        week = self._week([], today=D(2026, 12, 1))
        self.assertEqual(week["sessions"]["missed"], 0)
        self.assertEqual(week["sessions"]["upcoming"], 10)
        self.assertEqual(self._cells(week)["run"],
                         [None, None, None, "planned", None, None, "planned"])

    def test_nothing_is_dashed_when_activities_could_not_be_read(self) -> None:
        week = self._week([], activities_ok=False)
        self.assertEqual(week["sessions"]["missed"], 0)
        self.assertNotIn("missed", sum(self._cells(week).values(), []))
        self.assertFalse(week["activities_ok"])

    def test_any_date_in_the_week_names_the_week(self) -> None:
        week = self._week([], week_start=D(2026, 12, 11))
        self.assertEqual(week["week_start"], "2026-12-07")

    def test_a_week_without_a_plan_says_so(self) -> None:
        week = cp.build_week([], [], week_start=MONDAY, today=TODAY)
        self.assertFalse(week["has_plan"])
        self.assertIsNone(week["minutes"]["pct"])
        self.assertEqual(self._cells(week)["swim"], [None] * 7)


class CoachSummaryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.summary = cp.summarise_for_coach(ReportTests_report())

    def test_it_carries_minutes_sessions_by_sport_and_dated_misses(self) -> None:
        s = self.summary
        self.assertEqual(s["window"], {"start": "2026-11-09", "end": "2026-12-10",
                                       "full_weeks": 4})
        self.assertGreater(s["minutes"]["planned"], s["minutes"]["done"])
        self.assertEqual(s["sessions_by_sport"]["swim"], {"planned": 14, "done": 7})
        self.assertEqual(s["sessions_by_sport"]["lift"], {"planned": 14, "done": 14})
        self.assertNotIn("brick", s["sessions_by_sport"])        # none planned
        self.assertEqual(s["missed_key_total"], 7)
        self.assertEqual(s["missed_key_by_sport"], {"swim": 7})
        self.assertEqual(s["missed_key_sessions"][0],
                         {"date": "2026-12-07", "sport": "swim", "title": "Swim — technique"})
        self.assertEqual(s["key_sessions"], {"due": 22, "done": 15, "hit_rate_pct": 68})
        self.assertEqual(len(s["by_week"]), 5)

    def test_it_is_short_enough_for_every_turn(self) -> None:
        self.assertLess(len(json.dumps(self.summary)), 2600)

    def test_no_plan_or_no_activity_read_gives_no_summary(self) -> None:
        self.assertIsNone(cp.summarise_for_coach(cp.build_report([], [], today=TODAY)))
        unreadable = cp.build_report(cp.normalise_plan(_week_plan(MONDAY)[0]), [],
                                     today=TODAY, activities_ok=False)
        self.assertIsNone(cp.summarise_for_coach(unreadable))
        self.assertIsNone(cp.summarise_for_coach(None))
        self.assertIsNone(cp.summarise_for_coach({"error": "boom"}))

    def test_coach_summary_never_raises(self) -> None:
        with patch.object(cp, "report", side_effect=RuntimeError("database is locked")):
            self.assertIsNone(cp.coach_summary(TODAY))


def ReportTests_report() -> dict:
    ReportTests.setUpClass()
    return ReportTests.report


class ActivityReadTests(unittest.TestCase):
    START = D(2026, 11, 9)

    def _load(self, activities, **extra) -> dict:
        return {"period_days": 42, "activities": activities, **extra}

    def test_a_sound_list_is_trusted(self) -> None:
        activities, ok, known_from = cp.activities_from_load(
            self._load([_act("2026-12-08", "run")]), start=self.START, today=TODAY)
        self.assertTrue(ok)
        self.assertIsNone(known_from)
        self.assertEqual(len(activities), 1)

    def test_a_stale_list_cannot_prove_a_miss(self) -> None:
        _, ok, _ = cp.activities_from_load(
            self._load([_act("2026-12-01", "run")], stale=True), start=self.START, today=TODAY)
        self.assertFalse(ok)

    def test_an_empty_or_broken_read_cannot_prove_a_miss(self) -> None:
        for load in (None, {}, {"error": "x"}, {"activities": "none"}, self._load([]),
                     self._load([_act("2026-12-08", "run", manual=True)])):
            self.assertFalse(cp.activities_from_load(load, start=self.START, today=TODAY)[1], load)

    def test_a_shorter_window_marks_where_it_starts(self) -> None:
        _, ok, known_from = cp.activities_from_load(
            {"period_days": 14, "activities": [_act("2026-12-08", "run")]},
            start=self.START, today=TODAY)
        self.assertTrue(ok)
        self.assertEqual(known_from, D(2026, 11, 26))

    def test_a_list_cut_short_by_garmins_cap_marks_where_it_starts(self) -> None:
        many = [_act(_iso(D(2026, 11, 20), n % 20), "run", 30 + n) for n in range(80)]
        _, ok, known_from = cp.activities_from_load(
            self._load(many), start=self.START, today=TODAY)
        self.assertTrue(ok)
        self.assertEqual(known_from, D(2026, 11, 21))

    def test_a_failed_fetch_is_not_an_empty_month(self) -> None:
        with patch.object(garmin_source, "get_recent_load", side_effect=RuntimeError("down")):
            self.assertEqual(cp.fetch_activities(self.START, TODAY), ([], False, None))

    def test_the_fetch_reaches_back_past_the_window(self) -> None:
        with patch.object(garmin_source, "get_recent_load",
                          return_value=self._load([_act("2026-12-08", "run")])) as read:
            cp.fetch_activities(self.START, TODAY)
        self.assertGreaterEqual(read.call_args.args[0], (TODAY - self.START).days + 1)


class StoredPlanTests(unittest.TestCase):
    """The fetchers against a real, throwaway plan store. Garmin is never asked:
    the activity list is handed in or the reader is patched."""

    def setUp(self) -> None:
        self._old_path, self._old_local = db._DB_PATH, db._local
        self._tmp = tempfile.TemporaryDirectory()
        db._DB_PATH = pathlib.Path(self._tmp.name) / "compliance.db"
        db._local = threading.local()
        db.stage_event_profile({
            "event_name": "IRONMAN 70.3 Victoria", "event_date": "2027-05-30",
            "distances": {"swim_km": 1.9, "bike_km": 90.0, "run_km": 21.1},
            "goal": {"target": "5:00"}, "mode": "TRIATHLON",
            "provenance": {field: "confirmed_by_user"
                           for field in coaching_contract.PROFILE_FIELDS},
        })
        db.activate_pending_event_profile()
        for week in range(-4, 1):
            monday = MONDAY + datetime.timedelta(weeks=week)
            days, lifts = _week_plan(monday)
            for row in days:
                db.upsert_plan_day({**row, "week_index": week + 4, "why": "",
                                    "is_rest": 0})
            for row in lifts:
                db.upsert_plan_strength({**row, "routine": None})

    def tearDown(self) -> None:
        connection = getattr(db._local, "conn", None)
        if connection is not None:
            connection.close()
        db._DB_PATH, db._local = self._old_path, self._old_local
        self._tmp.cleanup()

    def _load(self) -> dict:
        activities: list[dict] = []
        for week in range(-4, 1):
            monday = MONDAY + datetime.timedelta(weeks=week)
            activities += [a for a in _full_week_done(monday, skip=(2,))
                           if a["date"] < TODAY.isoformat()]
        return {"period_days": 42, "activities": activities}

    def test_the_report_reads_the_stored_plan(self) -> None:
        report = cp.report(4, TODAY, load=self._load())
        self.assertNotIn("error", report)
        self.assertTrue(report["has_plan"])
        swims = report["totals"]["sessions_by_sport"]["swim"]
        self.assertEqual(swims, {"planned": 14, "done": 9, "missed": 5})
        self.assertEqual(report["totals"]["sessions_by_sport"]["lift"]["planned"], 14)
        self.assertEqual([m["date"] for m in report["missed_key"]],
                         ["2026-12-09", "2026-12-02", "2026-11-25", "2026-11-18", "2026-11-11"])

    def test_the_week_view_defaults_to_the_current_week(self) -> None:
        week = cp.week_view(None, TODAY, load=self._load())
        self.assertEqual(week["week_start"], MONDAY.isoformat())
        self.assertEqual(week["by_sport"][0]["cells"],
                         ["done", None, "missed", None, "planned", None, None])
        self.assertEqual(week["sessions"]["planned"], 10)

    def test_a_week_still_to_come_needs_no_activity_read(self) -> None:
        with patch.object(garmin_source, "get_recent_load",
                          side_effect=AssertionError("must not be read")):
            week = cp.week_view("2026-12-01", D(2026, 11, 20))
        self.assertTrue(week["activities_ok"])
        self.assertEqual(week["sessions"]["upcoming"], 10)

    def test_the_coach_summary_comes_from_the_same_report(self) -> None:
        with patch.object(garmin_source, "get_recent_load", return_value=self._load()):
            summary = cp.coach_summary(TODAY)
        self.assertEqual(summary["sessions_by_sport"]["swim"], {"planned": 14, "done": 9})
        self.assertEqual(summary["missed_key_by_sport"], {"swim": 5})
        self.assertEqual(summary["missed_key_sessions"][0]["date"], "2026-12-09")

    def test_garmin_being_down_means_no_summary_and_no_misses(self) -> None:
        with patch.object(garmin_source, "get_recent_load", side_effect=RuntimeError("down")):
            self.assertIsNone(cp.coach_summary(TODAY))
            report = cp.report(4, TODAY)
            week = cp.week_view(None, TODAY)
        self.assertFalse(report["activities_ok"])
        self.assertEqual(report["missed"], [])
        self.assertEqual(week["sessions"]["missed"], 0)

    def test_a_bad_week_count_falls_back_to_four(self) -> None:
        self.assertEqual(cp.report("lots", TODAY, load=self._load())["weeks"], 4)

    def test_the_readers_never_raise(self) -> None:
        with patch.object(cp, "planned_sessions", side_effect=RuntimeError("locked")):
            self.assertIn("error", cp.report(4, TODAY, load=self._load()))
            self.assertIn("error", cp.week_view(None, TODAY, load=self._load()))
            self.assertIsNone(cp.coach_summary(TODAY))


class RealBuilderTests(unittest.TestCase):
    """The rows the 70.3 builder really writes, read back through the fetchers."""

    @classmethod
    def setUpClass(cls) -> None:
        from app import plan, zones
        cls._old_path, cls._old_local = db._DB_PATH, db._local
        cls._tmp = tempfile.TemporaryDirectory()
        db._DB_PATH = pathlib.Path(cls._tmp.name) / "builder.db"
        db._local = threading.local()
        no_zones = {"zones": {}, "lt_hr": None, "lt_speed_mps": None, "ftp_w": None,
                    "max_hr": None, "resting_hr": None, "errors": []}
        with patch.object(garmin_source, "get_client", side_effect=RuntimeError("offline")), \
             patch.object(zones, "get", return_value=no_zones):
            db.stage_event_profile({
                "event_name": "IRONMAN 70.3 Victoria", "event_date": "2027-05-30",
                "distances": {"swim_km": 1.9, "bike_km": 90.0, "run_km": 21.1},
                "goal": {"target": "5:00"}, "mode": "TRIATHLON",
                "provenance": {field: "confirmed_by_user"
                               for field in coaching_contract.PROFILE_FIELDS},
                "recovery_until": "2026-11-01",
            })
            db.activate_pending_event_profile()
            plan.seed(D(2026, 10, 20))
            cls.sessions = cp.planned_sessions(D(2026, 10, 20), D(2027, 5, 30))

    @classmethod
    def tearDownClass(cls) -> None:
        connection = getattr(db._local, "conn", None)
        if connection is not None:
            connection.close()
        db._DB_PATH, db._local = cls._old_path, cls._old_local
        cls._tmp.cleanup()

    def _week(self, monday: str) -> list[dict]:
        end = _iso(D.fromisoformat(monday), 6)
        return [s for s in self.sessions if monday <= s["date"] <= end]

    def test_a_base_week_has_its_swims_long_sessions_and_lifts(self) -> None:
        week = self._week("2026-11-30")
        by_sport: dict[str, int] = {}
        for session in week:
            by_sport[session["sport"]] = by_sport.get(session["sport"], 0) + 1
        self.assertEqual(by_sport, {"swim": 3, "bike": 2, "run": 2, "lift": 3})
        kinds = sorted(s["kind"] for s in week if s["key_session"])
        self.assertEqual(kinds, ["long_ride", "long_run", "swim", "swim", "swim"])

    def test_a_recovery_week_drops_the_friday_swim_and_nothing_is_a_rest_session(self) -> None:
        week = self._week("2026-12-14")
        self.assertEqual(sum(1 for s in week if s["sport"] == "swim"), 2)
        self.assertNotIn("2026-12-18", [s["date"] for s in week if s["sport"] != "lift"])
        self.assertTrue(all(s["minutes"] > 0 for s in week))

    def test_a_build_week_brick_is_a_ride_and_a_run(self) -> None:
        brick = next(s for s in self._week("2027-03-15") if s["sport"] == "brick")
        self.assertEqual(brick["kind"], "brick")
        self.assertGreaterEqual(brick["parts"]["run"], 10)
        self.assertEqual(brick["parts"]["bike"] + brick["parts"]["run"], brick["minutes"])

    def test_race_day_and_the_week_before_it(self) -> None:
        self.assertNotIn("2027-05-30", [s["date"] for s in self.sessions])
        race_week = self._week("2027-05-24")
        self.assertEqual([s["date"] for s in race_week if s["sport"] == "lift"], ["2027-05-24"])

    def test_a_done_week_matches_end_to_end(self) -> None:
        today = D(2026, 12, 7)
        done = []
        for session in self._week("2026-11-30"):
            for sport, minutes in session["parts"].items():
                done.append(_act(session["date"], "strength" if sport == "lift" else sport,
                                 minutes, 10.0))
        week = cp.week_view("2026-11-30", today, load={"period_days": 14, "activities": done})
        self.assertEqual(week["sessions"], {"done": 10, "missed": 0, "planned": 10,
                                            "partial": 0, "upcoming": 0})
        self.assertEqual(week["minutes"]["pct"], 100)
        self.assertEqual(week["phase"], "base")


class RouteTests(unittest.TestCase):
    def setUp(self) -> None:
        app = FastAPI()
        app.include_router(routes_compliance.router)
        self.client = TestClient(app)

    def test_the_report_route_passes_the_week_count(self) -> None:
        with patch.object(cp, "report", return_value={"weeks": 2, "has_plan": True}) as report:
            response = self.client.get("/api/compliance?weeks=2")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["weeks"], 2)
        self.assertEqual(response.headers["cache-control"], "no-store")
        report.assert_called_once_with(2)

    def test_the_week_count_defaults_to_four_and_is_clamped(self) -> None:
        with patch.object(cp, "report", return_value={"has_plan": False}) as report:
            self.client.get("/api/compliance")
            self.client.get("/api/compliance?weeks=500")
            self.client.get("/api/compliance?weeks=-3")
        self.assertEqual([call.args[0] for call in report.call_args_list], [4, cp.MAX_WEEKS, 1])

    def test_a_week_count_that_is_not_a_number_is_a_bad_request(self) -> None:
        self.assertEqual(self.client.get("/api/compliance?weeks=many").status_code, 422)

    def test_the_week_route_defaults_to_this_week(self) -> None:
        with patch.object(cp, "week_view", return_value={"week_start": "2026-12-07"}) as view:
            response = self.client.get("/api/compliance/week")
        self.assertEqual(response.status_code, 200)
        view.assert_called_once_with(None)

    def test_the_week_route_takes_a_start_date(self) -> None:
        with patch.object(cp, "week_view", return_value={"week_start": "2026-11-30"}) as view:
            response = self.client.get("/api/compliance/week?start=2026-12-02")
        self.assertEqual(response.json()["week_start"], "2026-11-30")
        view.assert_called_once_with("2026-12-02")

    def test_a_malformed_start_date_is_a_bad_request(self) -> None:
        with patch.object(cp, "week_view") as view:
            response = self.client.get("/api/compliance/week?start=next-week")
        self.assertEqual(response.status_code, 400)
        self.assertIn("YYYY-MM-DD", response.json()["error"])
        view.assert_not_called()

    def test_a_failed_read_is_a_server_error_with_a_reason(self) -> None:
        with patch.object(cp, "report", return_value={"error": "OperationalError: locked",
                                                      "has_plan": False}), \
             patch.object(cp, "week_view", return_value={"error": "OperationalError: locked"}):
            self.assertEqual(self.client.get("/api/compliance").status_code, 500)
            self.assertEqual(self.client.get("/api/compliance/week").status_code, 500)


if __name__ == "__main__":
    unittest.main()
