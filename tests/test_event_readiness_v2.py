"""70.3 readiness, version 2: four parts, each scored against where the block
should be today, each with its own sentence. No network: every input is built
by hand."""
from __future__ import annotations

import datetime
import json
import unittest
from unittest.mock import patch

from app import compliance, config, event_readiness as er, half_iron_plan as hip

D = datetime.date
TODAY = D(2026, 12, 14)                    # a Monday in base, 23 weeks out
MONDAY = TODAY

P703 = {
    "id": "ironman-70-3-victoria-2027-05-30-test",
    "event": "IRONMAN 70.3 Victoria", "mode": "TRIATHLON", "date": "2027-05-30",
    "disciplines_and_distances": {"swim_km": 1.9, "bike_km": 90.0, "run_km": 21.1},
    "goal": {"target": "5:00",
             "split": {"swim": "0:37", "T": "0:08", "bike": "2:36", "run": "1:39"}},
    "pacing_targets": {"run_goal_min_per_km": "4:41", "swim_goal_per_100m": "1:57",
                       "bike_hr_bpm": "142-152"},
    "recovery_until": "2026-11-01",
}
T100 = {"id": "t100-vancouver-2026", "event_name": "T100 Vancouver", "mode": "TRIATHLON",
        "distances": {"swim_km": 2.0, "bike_km": 80.0, "run_km": 18.0}}
MARATHON = {"event_name": "TCS Toronto Waterfront Marathon", "mode": "MARATHON",
            "distances": {"run_km": 42.2}}


def _iso(day: datetime.date, offset: int = 0) -> str:
    return (day + datetime.timedelta(days=offset)).isoformat()


def _act(date: str, sport: str, minutes: float, km: float | None = None, **extra) -> dict:
    return {"date": date, "sport": sport, "minutes": minutes, "km": km,
            "name": extra.pop("name", f"{sport} {date}"),
            "start_local": f"{date}T07:00:00", **extra}


def _plan_rows(monday: datetime.date) -> tuple[list[dict], list[dict]]:
    def day(offset, discipline, title, minutes, intensity="Z2"):
        return {"date": _iso(monday, offset), "discipline": discipline, "title": title,
                "duration_min": minutes, "intensity": intensity, "is_rest": False,
                "phase": "base", "structure": {}}
    days = [day(0, "swim", "Swim — technique", 50), day(1, "bike", "Bike — sweet spot", 60),
            day(2, "swim", "Swim — CSS intervals", 55), day(3, "run", "Run — tempo", 50),
            day(4, "swim", "Swim — endurance", 50), day(5, "bike", "Long ride — 130 min", 130),
            day(6, "run", "Long run — 13 km", 79, "long")]
    lifts = [{"date": _iso(monday, offset), "discipline": "strength", "title": "Full Body",
              "duration_min": 45} for offset in (0, 2, 4)]
    return days, lifts


def _done_week(monday: datetime.date, *, skip_swims: tuple[int, ...] = (),
               swim_minutes: float = 40) -> list[dict]:
    rows = [(1, "bike", 60, 30.0), (3, "run", 50, 10.0), (5, "bike", 130, 58.0),
            (6, "run", 79, 13.0)]
    rows += [(offset, "swim", swim_minutes, 2.0) for offset in (0, 2, 4)
             if offset not in skip_swims]
    out = [_act(_iso(monday, offset), sport, minutes, km) for offset, sport, minutes, km in rows]
    out += [_act(_iso(monday, offset), "strength", 45) for offset in (0, 2, 4)]
    return out


def _block(*, skip_swims: dict[int, tuple[int, ...]] | None = None, swim_minutes: float = 40
           ) -> tuple[list[dict], list[dict]]:
    """Six weeks of plan and what was done, ending the day before TODAY."""
    days: list[dict] = []
    lifts: list[dict] = []
    activities: list[dict] = []
    for week in range(-6, 1):
        monday = MONDAY + datetime.timedelta(weeks=week)
        week_days, week_lifts = _plan_rows(monday)
        days += week_days
        lifts += week_lifts
        if week < 0:
            activities += _done_week(monday, skip_swims=(skip_swims or {}).get(week, ()),
                                     swim_minutes=swim_minutes)
    return compliance.normalise_plan(days, None, lifts), activities


def _pmc(ramp_per_week: float, ctl: float = 60.0, days: int = 60) -> dict:
    series = [{"date": _iso(TODAY, -(days - 1 - i)),
               "ctl": round(ctl - ramp_per_week * (days - 1 - i) / 7, 2)} for i in range(days)]
    return {"series": series,
            "current": {"ctl": ctl, "atl": ctl, "tsb": 0.0, "ramp_7d": ramp_per_week}}


GOOD_ZONES = {"ftp_w": 240, "lt_speed_mps": 4.2}
HALF_1_30 = 90 * 60.0


def _score(**overrides) -> dict:
    plan, activities = _block()
    args = dict(profile=P703, days_left=167, today=TODAY, activities=activities,
                activities_ok=True, plan_sessions=plan, pmc=_pmc(3.0), zones=GOOD_ZONES,
                half_prediction_s=HALF_1_30)
    args.update(overrides)
    return er.readiness_v2(**args)


class ProfileTests(unittest.TestCase):
    def test_a_70_3_is_recognised_by_name_or_by_course(self) -> None:
        self.assertTrue(er.is_half_iron(P703))
        self.assertTrue(er.is_half_iron({"event": "Local long course", "mode": "TRIATHLON",
                                         "distances": {"swim_km": 1.9, "bike_km": 90,
                                                       "run_km": 21.1}}))
        for other in (T100, MARATHON, {}, None, "70.3"):
            self.assertFalse(er.is_half_iron(other), other)

    def test_the_goal_is_read_from_the_profile_and_nothing_is_invented(self) -> None:
        goal = er.goal_demands(P703)
        self.assertEqual(goal["swim"]["pace_s_per_100m"], 117.0)
        self.assertEqual(goal["bike"]["speed_kmh"], 34.6)
        self.assertEqual(goal["run"]["pace_s_per_km"], 281.0)
        self.assertEqual(er.goal_demands({**P703, "goal": {"target": "finish"},
                                          "pacing_targets": None}), {})

    def test_paces_fall_back_to_the_split_and_distance(self) -> None:
        goal = er.goal_demands({**P703, "pacing_targets": {}})
        self.assertAlmostEqual(goal["swim"]["pace_s_per_100m"], 37 * 60 / 19, places=1)
        self.assertAlmostEqual(goal["run"]["pace_s_per_km"], 99 * 60 / 21.1, places=1)

    def test_the_block_position_matches_the_plan_builder(self) -> None:
        race = D(2027, 5, 30)
        with patch.object(hip, "recovery_until", return_value=D(2026, 11, 1)):
            day = D(2026, 10, 20)
            while day <= D(2027, 6, 2):
                position = er.block_position(P703, day)
                self.assertEqual(position["phase"], hip.phase_for(day, race), day)
                self.assertEqual(position["weeks_out"], hip.weeks_out(day, race), day)
                day += datetime.timedelta(days=1)

    def test_today_is_base_twenty_three_weeks_out(self) -> None:
        self.assertEqual(er.block_position(P703, TODAY), {"phase": "base", "weeks_out": 23})
        self.assertEqual(er.block_position({"date": "soon"}, TODAY),
                         {"phase": None, "weeks_out": None})


class DurabilityTargetTests(unittest.TestCase):
    DIST = {"swim": 1.9, "bike": 90.0, "run": 21.1}

    def test_nothing_long_is_due_in_recovery(self) -> None:
        self.assertEqual(er.durability_targets("recovery", 30, self.DIST), {})
        self.assertEqual(er.durability_targets(None, None, self.DIST), {})

    def test_targets_follow_the_plan_with_a_little_leniency(self) -> None:
        # The plan's long ride is 165 min and its long run 16 km at the end of base.
        targets = er.durability_targets("base", 17, self.DIST)
        self.assertEqual(targets["ride_min"], round(165 * er.DURABILITY_LENIENCY))
        self.assertEqual(targets["run_km"], round(16 * er.DURABILITY_LENIENCY, 1))
        self.assertNotIn("brick_run_min", targets)                # bricks begin in build

    def test_targets_grow_through_the_block(self) -> None:
        order = [("base", 28), ("base", 20), ("build", 14), ("build", 10),
                 ("specific", 6), ("specific", 3), ("peak", 2)]
        rides = [er.durability_targets(phase, n, self.DIST)["ride_min"] for phase, n in order]
        runs = [er.durability_targets(phase, n, self.DIST)["run_km"] for phase, n in order]
        self.assertEqual(rides, sorted(rides))
        self.assertEqual(runs, sorted(runs))
        self.assertIn("brick_run_min", er.durability_targets("build", 12, self.DIST))

    def test_the_longest_sessions_come_from_the_last_six_weeks(self) -> None:
        activities = [
            _act("2026-10-01", "run", 150, 30.0),                 # too old
            _act("2026-12-06", "run", 79, 13.0), _act("2026-12-10", "run", 50, 10.0),
            _act("2026-12-05", "bike", 135, 60.0), _act("2026-12-08", "bike", 60, 30.0),
            _act("2026-12-09", "swim", 45, 2.1), _act("2026-12-07", "swim", 40, 1.6),
        ]
        best = er.longest_efforts(activities, TODAY)
        self.assertEqual(best, {"swim_km": 2.1, "ride_min": 135, "run_km": 13.0,
                                "brick_run_min": None})

    def test_a_run_straight_off_a_ride_is_a_brick(self) -> None:
        multisport = [
            _act("2026-12-12", "bike", 150, 70.0, multisport_parent=77),
            _act("2026-12-12", "run", 22, 4.5, multisport_parent=77),
        ]
        self.assertEqual(er.longest_efforts(multisport, TODAY)["brick_run_min"], 22)
        back_to_back = [
            _act("2026-12-12", "bike", 150, 70.0, start_local="2026-12-12T08:00:00",
                 activity_end_local="2026-12-12T10:30:00"),
            _act("2026-12-12", "run", 18, 3.6, start_local="2026-12-12T10:40:00"),
        ]
        self.assertEqual(er.longest_efforts(back_to_back, TODAY)["brick_run_min"], 18)
        hours_apart = [
            _act("2026-12-12", "bike", 150, 70.0, start_local="2026-12-12T08:00:00",
                 activity_end_local="2026-12-12T10:30:00"),
            _act("2026-12-12", "run", 40, 8.0, start_local="2026-12-12T17:00:00"),
        ]
        self.assertIsNone(er.longest_efforts(hours_apart, TODAY)["brick_run_min"])


class ShapeTests(unittest.TestCase):
    def test_the_original_top_level_keys_are_still_there(self) -> None:
        result = _score()
        for key in ("available", "score", "label", "limiter_note", "components",
                    "event_label", "days_left", "capped_by", "lowest_volume_bucket", "basis"):
            self.assertIn(key, result)
        self.assertEqual(result["version"], 2)
        self.assertEqual(result["event_label"], "70.3")
        self.assertEqual(result["days_left"], 167)
        self.assertEqual((result["phase"], result["weeks_out"]), ("base", 23))

    def test_every_part_has_a_score_a_weight_a_sentence_and_has_data(self) -> None:
        result = _score()
        self.assertEqual(set(result["components"]),
                         {"adherence", "capability", "fitness", "durability"})
        self.assertEqual(set(result["component_order"]), set(result["components"]))
        for name, part in result["components"].items():
            for key in ("score", "weight", "sentence", "has_data", "label", "effective_weight"):
                self.assertIn(key, part, name)
            self.assertIsInstance(part["sentence"], str)
            self.assertTrue(part["sentence"])
            self.assertNotIn("—", part["sentence"])
        self.assertAlmostEqual(sum(p["weight"] for p in result["components"].values()), 1.0)

    def test_the_readiness_entry_point_sends_a_70_3_to_v2(self) -> None:
        plan, activities = _block()
        result = er.readiness(load14={}, training_load={}, readiness_score=None, days_left=167,
                              profile=P703, activities=activities, plan_sessions=plan,
                              pmc=_pmc(3.0), zones=GOOD_ZONES, half_prediction_s=HALF_1_30,
                              today=TODAY, activities_ok=True)
        self.assertEqual(result["version"], 2)
        self.assertEqual(result["score"], _score()["score"])

    def test_the_original_arguments_alone_still_give_components(self) -> None:
        # This call shape is what returned `components: null` for the 70.3.
        result = er.readiness(load14={"by_sport": {"run": {"km": 20}}},
                              training_load={"load_ratio": 1.0}, readiness_score=70,
                              days_left=167, profile=P703)
        self.assertTrue(result["available"])
        self.assertIsInstance(result["components"], dict)
        self.assertEqual(len(result["components"]), 4)
        self.assertFalse(any(p["has_data"] for p in result["components"].values()))
        self.assertIsNone(result["score"])
        self.assertEqual(result["label"], "Not enough data")
        self.assertTrue(result["limiter_note"])

    def test_distances_saved_as_text_still_score(self) -> None:
        # A profile confirmed in chat can persist "1.9" rather than 1.9. Every
        # other reader accepts that; this one used to find no distances at all.
        texty = {**P703, "disciplines_and_distances": {"swim_km": "1.9", "bike_km": "90 km",
                                                       "run_km": " 21.1 "}}
        self.assertEqual(er.race_distances(texty), {"swim": 1.9, "bike": 90.0, "run": 21.1})
        self.assertTrue(er.is_half_iron({**texty, "event": "Long course"}))
        result = _score(profile=texty)
        self.assertEqual(len(result["components"]), 4)
        self.assertEqual(result["score"], _score()["score"])
        for junk in ("far", "", "-3", "0", "1.9 miles", None, True):
            self.assertEqual(er.race_distances({"distances": {"run_km": junk}}), {}, junk)

    def test_components_is_never_null(self) -> None:
        for profile in ({"event_name": "Mystery"}, None):
            result = er.readiness(load14={}, training_load={}, readiness_score=None,
                                  days_left=10, profile=profile)
            self.assertEqual(result["components"], {})
            self.assertFalse(result["available"])

    def test_the_result_is_json(self) -> None:
        json.dumps(_score())

    def test_other_events_keep_the_volume_model(self) -> None:
        t100 = er.readiness(load14={"by_sport": {"swim": {"km": 8}, "bike": {"km": 170},
                                                 "run": {"km": 30}}},
                            training_load={"load_ratio": 1.0}, readiness_score=80,
                            days_left=30, profile=T100, activities=[])
        self.assertNotIn("version", t100)
        self.assertEqual(set(t100["components"]) - {"load_balance", "long_run"},
                         {"swim", "bike", "run"})
        marathon = er.readiness(load14={"by_sport": {"run": {"km": 140}}},
                                training_load={"load_ratio": 1.0}, readiness_score=95,
                                days_left=30, profile=MARATHON,
                                activities=[{"sport": "run", "km": 17.5}])
        self.assertEqual(marathon["capped_by"], "long_run")
        self.assertIn("17.5 km", marathon["limiter_note"])


class ScoreTests(unittest.TestCase):
    def test_a_block_that_is_on_schedule_scores_high_with_no_limiter(self) -> None:
        result = _score()
        self.assertGreaterEqual(result["score"], 85)
        self.assertEqual(result["label"], "On track")       # "Race ready" waits for the peak
        self.assertIsNone(result["limiter"])
        self.assertEqual(result["limiter_note"], "Nothing is holding this back right now.")
        self.assertEqual(result["missing"], [])

    def test_race_ready_is_only_said_near_the_race(self) -> None:
        late = D(2027, 5, 12)                                # peak week
        long_work = [
            _act("2027-05-01", "bike", 240, 110.0, multisport_parent=9),
            _act("2027-05-01", "run", 30, 6.0, multisport_parent=9),
            _act("2027-05-02", "run", 110, 20.0), _act("2027-05-05", "swim", 45, 2.4),
        ]
        result = er.readiness_v2(profile=P703, today=late, pmc=_pmc(0.0),
                                 half_prediction_s=HALF_1_30, activities=long_work,
                                 activities_ok=True)
        self.assertEqual(result["phase"], "peak")
        self.assertEqual(result["components"]["durability"]["score"], 100)
        self.assertEqual(result["label"], "Race ready")
        self.assertIsNone(result["capped_by"])

    def test_a_score_resting_on_too_little_is_held_down(self) -> None:
        # Only the fitness trend can be scored: a fifth of the weight.
        result = er.readiness_v2(profile=P703, today=TODAY, pmc=_pmc(3.0))
        self.assertEqual(result["components"]["fitness"]["score"], 100)
        self.assertEqual(result["coverage"], 0.2)
        self.assertEqual(result["score"], er.UNVERIFIED_CEILING)
        self.assertEqual(result["capped_by"], "missing_data")
        self.assertEqual(result["limiter_note"],
                         "Held to 70: only fitness trend could be scored. "
                         "The rest has no data yet.")
        self.assertNotIn(result["label"], ("On track", "Race ready"))
        # A low score is not lifted, and a full read is not held.
        low = er.readiness_v2(profile=P703, today=TODAY, pmc=_pmc(-3.0))
        self.assertEqual(low["score"], 20)
        self.assertIsNone(low["capped_by"])
        self.assertEqual(_score()["coverage"], 1.0)
        self.assertIsNone(_score()["capped_by"])

    def test_an_unmeasured_goal_leg_cannot_read_on_track(self) -> None:
        # Winter: every ride is on the trainer, so the bike, the leg furthest
        # from goal, has no evidence. The legs that do have data must not
        # carry the label to "On track".
        plan, activities = _block()
        indoor = [dict(a, type_key="indoor_cycling") if a["sport"] == "bike" else a
                  for a in activities]
        result = _score(activities=indoor)
        capability = result["components"]["capability"]
        self.assertFalse(capability["legs"]["bike"]["has_data"])
        self.assertEqual(capability["unmeasured_legs"], ["bike"])
        self.assertEqual(result["score"], er.UNMEASURED_LEG_CEILING)
        self.assertEqual(result["capped_by"], "unmeasured_leg")
        self.assertEqual(result["label"], "Close")
        self.assertTrue(result["limiter_note"].startswith(
            "Held to 84: the bike has no recent evidence against goal pace. Bike: "))
        # A leg with no stated goal is not held against the score.
        no_bike_goal = {**P703, "goal": {"target": "5:00", "split": {"swim": "0:37",
                                                                       "run": "1:39"}}}
        free = _score(activities=indoor, profile=no_bike_goal)
        self.assertEqual(free["components"]["capability"]["unmeasured_legs"], [])
        self.assertIsNone(free["capped_by"])
        self.assertEqual(free["label"], "On track")
        # And a full read is untouched.
        self.assertEqual(_score()["components"]["capability"]["unmeasured_legs"], [])

    def test_an_older_activity_list_still_proves_what_was_done(self) -> None:
        # Garmin did not answer, so the list is the last good one: it cannot
        # prove a miss, but the long ride in it still happened.
        result = _score(activities_ok=False)
        parts = result["components"]
        self.assertFalse(parts["adherence"]["has_data"])
        self.assertTrue(parts["durability"]["has_data"])
        self.assertEqual(parts["durability"]["score"], 100)
        self.assertTrue(parts["capability"]["legs"]["swim"]["has_data"])
        self.assertEqual(result["missing"], ["adherence"])

    def test_an_untrusted_empty_list_proves_nothing(self) -> None:
        parts = _score(activities=[], activities_ok=False)["components"]
        self.assertFalse(parts["durability"]["has_data"])
        self.assertFalse(parts["capability"]["legs"]["swim"]["has_data"])
        self.assertIn("could not be read", parts["durability"]["sentence"])

    def test_freshness_is_not_part_of_it(self) -> None:
        plan, activities = _block()
        scores = set()
        for readiness_score, ratio in ((20, 1.9), (95, 1.0), (None, None)):
            scores.add(er.readiness(
                load14={}, training_load={"load_ratio": ratio}, readiness_score=readiness_score,
                days_left=167, profile=P703, activities=activities, plan_sessions=plan,
                pmc=_pmc(3.0), zones=GOOD_ZONES, half_prediction_s=HALF_1_30,
                today=TODAY, activities_ok=True)["score"])
        self.assertEqual(len(scores), 1)
        self.assertNotIn("recovery", _score()["components"])
        self.assertNotIn("load_balance", _score()["components"])

    def test_the_weight_of_a_missing_part_is_shared_out(self) -> None:
        result = _score(pmc=None)
        parts = result["components"]
        self.assertFalse(parts["fitness"]["has_data"])
        self.assertIsNone(parts["fitness"]["score"])
        self.assertEqual(parts["fitness"]["effective_weight"], 0.0)
        self.assertAlmostEqual(sum(p["effective_weight"] for p in parts.values()), 1.0, places=2)
        self.assertEqual(result["missing"], ["fitness"])
        expected = sum(er.V2_WEIGHTS[n] * parts[n]["score"]
                       for n in ("adherence", "capability", "durability")) / 0.8
        self.assertEqual(result["score"], round(expected))

    def test_the_lowest_part_is_named_as_the_limiter(self) -> None:
        plan, activities = _block(skip_swims={w: (0, 2, 4) for w in range(-4, 0)})
        result = _score(plan_sessions=plan, activities=activities)
        self.assertEqual(result["limiter"], "adherence")
        self.assertTrue(result["limiter_note"].startswith("Plan adherence is the limiter."))
        self.assertLess(result["score"], _score()["score"])

    def test_the_score_stays_in_bounds_and_hostile_input_does_not_raise(self) -> None:
        for bad in (None, 42, "x", [], {}, [None, "x", {"sport": "run"}], float("nan")):
            result = er.readiness_v2(profile=P703, days_left=bad, today=bad, activities=bad,
                                     activities_ok=bad, plan_sessions=bad, pmc=bad, zones=bad,
                                     half_prediction_s=bad, activities_known_from=bad)
            self.assertTrue(result["available"])
            self.assertEqual(len(result["components"]), 4)
            if result["score"] is not None:
                self.assertTrue(0 <= result["score"] <= 100)


class AdherenceTests(unittest.TestCase):
    def test_missed_swims_are_counted_and_named(self) -> None:
        skipped = {-4: (0, 4), -3: (2,), -2: (0, 2), -1: (0, 4)}
        plan, activities = _block(skip_swims=skipped)
        part = _score(plan_sessions=plan, activities=activities)["components"]["adherence"]
        self.assertTrue(part["has_data"])
        self.assertEqual(part["sessions_planned"], 40)
        self.assertEqual(part["sessions_missed"], 7)
        self.assertEqual(part["sentence"], "33 of 40 planned sessions done in the last four "
                                           "weeks. Most missed: swims, 7 of 12.")
        self.assertEqual((part["key_done"], part["key_due"]), (13, 20))
        # Seven misses out of forty is 82% by count. Swims are key sessions, so
        # the score is lower than that.
        self.assertLess(part["score"], 82)

    def test_the_sport_named_is_the_one_whose_misses_cost_most(self) -> None:
        # Every lift skipped (12) and seven swims skipped: the swims are named,
        # because a swim is a key session and a lift is not.
        skipped = {-4: (0, 4), -3: (2,), -2: (0, 2), -1: (0, 4)}
        plan, activities = _block(skip_swims=skipped)
        no_lifts = [a for a in activities if a["sport"] != "strength"]
        part = _score(plan_sessions=plan, activities=no_lifts)["components"]["adherence"]
        self.assertEqual(part["sessions_by_sport"]["lift"]["missed"], 12)
        self.assertEqual(part["most_missed"], "swim")
        self.assertTrue(part["sentence"].endswith("Most missed: swims, 7 of 12."))
        # Long rides are named as rides.
        plan, activities = _block()
        no_long_rides = [a for a in activities if not (a["sport"] == "bike" and a["minutes"] == 130)]
        part = _score(plan_sessions=plan, activities=no_long_rides)["components"]["adherence"]
        self.assertTrue(part["sentence"].endswith("Most missed: rides, 4 of 8."))

    def test_a_full_block_scores_100(self) -> None:
        part = _score()["components"]["adherence"]
        self.assertEqual(part["score"], 100)
        self.assertEqual(part["sentence"],
                         "40 of 40 planned sessions done in the last four weeks.")

    def test_no_plan_or_no_activity_read_is_not_scored(self) -> None:
        no_plan = _score(plan_sessions=None)["components"]["adherence"]
        self.assertFalse(no_plan["has_data"])
        self.assertEqual(no_plan["sentence"], "No stored plan to compare against.")
        unread = _score(activities_ok=False)["components"]["adherence"]
        self.assertFalse(unread["has_data"])
        self.assertIn("nothing is counted as missed", unread["sentence"])

    def test_sessions_before_the_activity_list_begins_are_not_missed(self) -> None:
        plan, activities = _block()
        recent = [a for a in activities if a["date"] >= "2026-12-01"]
        part = _score(plan_sessions=plan, activities=recent,
                      activities_known_from=D(2026, 12, 1))["components"]["adherence"]
        self.assertEqual(part["sessions_missed"], 0)
        self.assertEqual(part["score"], 100)


class CapabilityTests(unittest.TestCase):
    def _legs(self, **overrides) -> dict:
        return _score(**overrides)["components"]["capability"]["legs"]

    def test_the_swim_is_measured_against_its_goal_pace(self) -> None:
        # 2 km in 40 min is 2:00 per 100 m against a 1:57 goal: inside base's allowance.
        swim = self._legs()["swim"]
        self.assertTrue(swim["has_data"])
        self.assertEqual((swim["goal"], swim["current"]), ("1:57/100 m", "2:00/100 m"))
        self.assertEqual(swim["score"], 100)
        self.assertEqual(swim["gap_pct"], 2.6)
        self.assertIn("rests included", swim["sentence"])

    def test_a_slow_swim_scores_low_and_leads_the_sentence(self) -> None:
        plan, activities = _block(swim_minutes=52)            # 2:36 per 100 m
        part = _score(plan_sessions=plan, activities=activities)["components"]["capability"]
        self.assertLess(part["legs"]["swim"]["score"], 60)
        self.assertEqual(part["weakest_leg"], "swim")
        self.assertTrue(part["sentence"].startswith("Swim is furthest from goal pace."))

    def test_the_same_pace_scores_lower_later_in_the_block(self) -> None:
        swims = [_act("2026-12-09", "swim", 42.5, 2.0)]       # 2:08 per 100 m, 9% off
        demand = er.goal_demands(P703)["swim"]
        base = er._swim_leg(demand, swims, "base")["score"]
        build = er._swim_leg(demand, swims, "build")["score"]
        peak = er._swim_leg(demand, swims, "peak")["score"]
        self.assertEqual(base, 100)
        self.assertGreater(base, build)
        self.assertGreater(build, peak)

    def test_short_swims_do_not_set_a_pace(self) -> None:
        plan, _ = _block()
        swim = self._legs(plan_sessions=plan,
                          activities=[_act("2026-12-09", "swim", 12, 0.6)])["swim"]
        self.assertFalse(swim["has_data"])
        self.assertIsNone(swim["score"])
        self.assertIn("not enough data", swim["sentence"])

    def test_the_bike_is_not_guessed_from_indoor_rides(self) -> None:
        activities = [_act("2026-12-05", "bike", 120, 70.0, type_key="indoor_cycling"),
                      _act("2026-12-08", "bike", 90, 50.0, name="Peloton Power Zone Ride")]
        bike = self._legs(activities=activities)["bike"]
        self.assertFalse(bike["has_data"])
        self.assertIsNone(bike["score"])
        self.assertEqual(bike["ftp_w"], 240)
        self.assertEqual(bike["longest_ride_min"], 120)
        self.assertIn("not enough data", bike["sentence"])
        self.assertIn("FTP is 240 W.", bike["sentence"])
        self.assertIn("Longest ride is 2 h 00.", bike["sentence"])

    def test_an_outdoor_ride_is_measured_against_the_split(self) -> None:
        activities = [_act("2026-12-05", "bike", 150, 75.0, type_key="road_biking")]
        bike = self._legs(activities=activities)["bike"]
        self.assertTrue(bike["has_data"])
        self.assertEqual(bike["current_kmh"], 30.0)
        self.assertEqual(bike["goal_kmh"], 34.6)
        self.assertEqual(bike["gap_pct"], 13.3)
        self.assertLess(bike["score"], 100)
        self.assertIn("2:36 split needs 34.6", bike["sentence"])

    def test_the_run_uses_the_half_prediction_with_a_cushion(self) -> None:
        run = self._legs()["run"]
        self.assertEqual(run["evidence"], "half_prediction")
        self.assertEqual(run["current"], "4:16/km")
        self.assertEqual(run["score"], 100)
        self.assertIn("1:30 fresh half", run["sentence"])
        slow = self._legs(half_prediction_s=120 * 60.0)["run"]      # 5:41 per km
        self.assertLess(slow["score"], 50)

    def test_the_run_falls_back_to_threshold_pace(self) -> None:
        run = self._legs(half_prediction_s=None)["run"]
        self.assertEqual(run["evidence"], "threshold")
        self.assertEqual(run["current"], "3:58/km threshold")
        self.assertTrue(run["has_data"])

    def test_no_prediction_and_no_threshold_is_not_enough_data(self) -> None:
        run = self._legs(half_prediction_s=None, zones={})["run"]
        self.assertFalse(run["has_data"])
        self.assertIn("not enough data", run["sentence"])

    def test_legs_without_data_are_named_not_scored(self) -> None:
        part = _score(activities=[], half_prediction_s=HALF_1_30)["components"]["capability"]
        self.assertTrue(part["has_data"])                     # the run leg still stands
        self.assertEqual(part["score"], part["legs"]["run"]["score"])
        self.assertIn("Not enough data for the swim or bike.", part["sentence"])

    def test_no_goal_means_no_pace_to_measure(self) -> None:
        part = _score(profile={**P703, "goal": {}, "pacing_targets": {}}
                      )["components"]["capability"]
        self.assertFalse(part["has_data"])
        self.assertIn("No goal splits are set", part["sentence"])


class FitnessTests(unittest.TestCase):
    def _fitness(self, pmc, today=TODAY) -> dict:
        return er.readiness_v2(profile=P703, today=today, pmc=pmc)["components"]["fitness"]

    def test_a_rise_inside_the_phase_band_scores_100(self) -> None:
        part = self._fitness(_pmc(3.0))
        self.assertEqual(part["score"], 100)
        self.assertEqual(part["ramp_per_week"], 3.0)
        self.assertEqual(part["target_ramp_per_week"], [1.0, 6.0])
        self.assertEqual(part["sentence"], "Fitness is rising about 3.0 a week. "
                                           "Base wants it rising 1 to 6 a week.")

    def test_falling_fitness_in_base_scores_low(self) -> None:
        part = self._fitness(_pmc(-2.0))
        self.assertEqual(part["score"], 40)
        self.assertIn("falling about 2.0 a week", part["sentence"])

    def test_rising_too_fast_is_marked_but_not_punished_hard(self) -> None:
        part = self._fitness(_pmc(8.0))
        self.assertEqual(part["score"], 80)
        self.assertIn("quicker than the plan asks", part["sentence"])

    def test_the_taper_lets_fitness_fall(self) -> None:
        part = self._fitness(_pmc(-3.0), today=D(2027, 5, 25))
        self.assertEqual(part["score"], 100)
        self.assertIn("taper", part["sentence"].lower())

    def test_recovery_is_not_scored(self) -> None:
        part = self._fitness(_pmc(-4.0), today=D(2026, 10, 25))
        self.assertFalse(part["has_data"])
        self.assertIsNone(part["score"])
        self.assertIn("Recovery block", part["sentence"])

    def test_no_history_is_not_scored(self) -> None:
        for pmc in (None, {}, {"error": "no activity training-load data available yet"}):
            part = self._fitness(pmc)
            self.assertFalse(part["has_data"])
            self.assertEqual(part["sentence"], "No training load history yet.")

    def test_a_short_history_uses_the_seven_day_change(self) -> None:
        pmc = {"series": [], "current": {"ctl": 50.0, "ramp_7d": 2.0}}
        self.assertEqual(self._fitness(pmc)["ramp_per_week"], 2.0)


class DurabilityTests(unittest.TestCase):
    def test_long_sessions_that_meet_this_point_in_the_block_score_100(self) -> None:
        part = _score()["components"]["durability"]
        self.assertEqual(part["score"], 100)
        self.assertEqual([item["key"] for item in part["items"]],
                         ["swim_km", "ride_min", "run_km"])
        self.assertIsNone(part["shortest"])

    def test_a_short_long_run_is_named_with_its_target(self) -> None:
        plan, activities = _block()
        activities = [a for a in activities if not (a["sport"] == "run" and a["km"] == 13.0)]
        part = _score(plan_sessions=plan, activities=activities)["components"]["durability"]
        self.assertEqual(part["shortest"], "run_km")
        self.assertLess(part["score"], 100)
        self.assertEqual(part["sentence"], "Longest run in six weeks is 10 km. "
                                           "This point in base asks for about 11.2 km.")
        run = next(item for item in part["items"] if item["key"] == "run_km")
        self.assertEqual((run["actual"], run["target"], run["pct"]), (10.0, 11.2, 89))

    def test_a_missing_discipline_is_said_plainly(self) -> None:
        plan, activities = _block()
        no_swims = [a for a in activities if a["sport"] != "swim"]
        part = _score(plan_sessions=plan, activities=no_swims)["components"]["durability"]
        self.assertTrue(part["sentence"].startswith("No swim recorded in six weeks."))

    def test_the_bar_rises_as_the_race_nears(self) -> None:
        _, activities = _block()
        shifted = []
        for row in activities:                                 # the same sessions, in April
            day = D.fromisoformat(row["date"]) + datetime.timedelta(weeks=18)
            shifted.append({**row, "date": day.isoformat(),
                            "start_local": f"{day.isoformat()}T07:00:00"})
        later = er.readiness_v2(profile=P703, today=TODAY + datetime.timedelta(weeks=18),
                                activities=shifted, activities_ok=True)
        self.assertEqual(later["phase"], "specific")
        self.assertLess(later["components"]["durability"]["score"], 80)
        self.assertIn("brick_run_min",
                      [item["key"] for item in later["components"]["durability"]["items"]])

    def test_recovery_and_unread_activities_are_not_scored(self) -> None:
        recovery = er.readiness_v2(profile=P703, today=D(2026, 10, 25), activities=[],
                                   activities_ok=True)["components"]["durability"]
        self.assertFalse(recovery["has_data"])
        self.assertIn("Recovery block", recovery["sentence"])
        unread = _score(activities=None)["components"]["durability"]
        self.assertFalse(unread["has_data"])
        self.assertIn("could not be read", unread["sentence"])


class LiveTests(unittest.TestCase):
    def setUp(self) -> None:
        er.clear_cache()
        self.addCleanup(er.clear_cache)

    def _load(self) -> dict:
        _, activities = _block()
        return {"period_days": 42, "activities": activities}

    def test_live_scores_a_70_3_from_the_plan_and_the_six_week_list(self) -> None:
        plan, _ = _block()
        slow = {"pmc": _pmc(3.0), "zones": GOOD_ZONES, "half_prediction_s": HALF_1_30}
        with patch.object(config, "active_event_profile", return_value=P703), \
             patch.object(config, "local_today", return_value=TODAY), \
             patch.object(config, "race_phase", return_value={"days_remaining": 167}), \
             patch.object(compliance, "planned_sessions", return_value=plan), \
             patch.object(er, "slow_inputs", return_value=slow):
            result = er.live(load42=self._load())
        self.assertEqual(result["version"], 2)
        self.assertEqual(result["days_left"], 167)
        self.assertEqual(result["score"], _score()["score"])

    def test_live_with_garmin_down_still_returns_components(self) -> None:
        from app import garmin_source
        slow = {"pmc": None, "zones": None, "half_prediction_s": None}
        with patch.object(config, "active_event_profile", return_value=P703), \
             patch.object(config, "local_today", return_value=TODAY), \
             patch.object(config, "race_phase", side_effect=RuntimeError("no db")), \
             patch.object(garmin_source, "get_recent_load", side_effect=RuntimeError("down")), \
             patch.object(compliance, "planned_sessions", side_effect=RuntimeError("no db")), \
             patch.object(er, "slow_inputs", return_value=slow):
            result = er.live()
        self.assertTrue(result["available"])
        self.assertEqual(len(result["components"]), 4)
        self.assertIsNone(result["score"])
        self.assertEqual(result["label"], "Not enough data")

    def test_live_never_raises(self) -> None:
        with patch.object(config, "active_event_profile", side_effect=RuntimeError("boom")):
            result = er.live(load42={})
        self.assertEqual(result["components"], {})
        self.assertFalse(result["available"])
        self.assertIn("RuntimeError", result["reason"])

    def test_live_keeps_the_volume_model_for_a_marathon(self) -> None:
        load = {"period_days": 42, "activities": [
            _act(_iso(TODAY, -3), "run", 100, 17.5), _act(_iso(TODAY, -20), "run", 60, 12.0)]}
        with patch.object(config, "active_event_profile", return_value=MARATHON), \
             patch.object(config, "local_today", return_value=TODAY), \
             patch.object(config, "race_phase", return_value={"days_remaining": 30}):
            result = er.live(load42=load, training_load={"load_ratio": 1.0}, readiness_score=80)
        self.assertNotIn("version", result)
        self.assertEqual(result["components"]["run"]["km_14d"], 17.5)    # the last 14 days only
        self.assertEqual(result["components"]["long_run"]["longest_km"], 17.5)

    def test_the_slow_inputs_are_read_once_and_shared(self) -> None:
        from app import fitness_trend, zones
        with patch.object(config, "active_event_profile", return_value=P703), \
             patch.object(config, "local_today", return_value=TODAY), \
             patch.object(fitness_trend, "get_pmc", return_value=_pmc(2.0)) as pmc, \
             patch.object(zones, "get", return_value=GOOD_ZONES), \
             patch.object(er, "_half_prediction_seconds", return_value=HALF_1_30):
            first = er.slow_inputs()
            second = er.slow_inputs()
        self.assertEqual(pmc.call_count, 1)
        self.assertEqual(first["half_prediction_s"], HALF_1_30)
        self.assertEqual(second["zones"], GOOD_ZONES)

    def test_a_failed_slow_read_is_a_null_not_an_error(self) -> None:
        from app import fitness_trend, zones
        with patch.object(config, "active_event_profile", return_value=P703), \
             patch.object(config, "local_today", return_value=TODAY), \
             patch.object(fitness_trend, "get_pmc", side_effect=RuntimeError("down")), \
             patch.object(zones, "get", side_effect=RuntimeError("down")), \
             patch.object(er, "_half_prediction_seconds", side_effect=RuntimeError("down")):
            self.assertEqual(er.slow_inputs(),
                             {"pmc": None, "zones": None, "half_prediction_s": None})


if __name__ == "__main__":
    unittest.main()
