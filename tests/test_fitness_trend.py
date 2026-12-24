from __future__ import annotations

import datetime
import unittest
from unittest.mock import patch

from app import fitness_trend, garmin_source


TODAY = datetime.date(2026, 12, 13)


def _history(daily_load: float, days_of_history: int):
    """An `activity_history` stand-in: one activity a day, as far back as asked or held."""
    asked: list[int] = []

    def read(days: int):
        asked.append(days)
        reach = min(days, days_of_history)
        rows = [{"activityId": i,
                 "startTimeLocal": f"{(TODAY - datetime.timedelta(days=i)).isoformat()} 07:00:00",
                 "activityTrainingLoad": daily_load} for i in range(reach + 1)]
        cutoff = (TODAY - datetime.timedelta(days=days)).isoformat()
        oldest = (TODAY - datetime.timedelta(days=reach)).isoformat()
        return {"activities": rows, "from": cutoff, "oldest_fetched": oldest,
                "complete": days_of_history >= days}
    read.asked = asked
    return read


class WarmUpTests(unittest.TestCase):
    def setUp(self) -> None:
        for module in (fitness_trend.config, garmin_source.config):
            patcher = patch.object(module, "local_today", return_value=TODAY)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(fitness_trend.config, "race_phase",
                               return_value={"days_remaining": 168})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _pmc(self, days: int, *, load: float = 70.0, history: int = 2000):
        reader = _history(load, history)
        with patch.object(garmin_source, "activity_history", side_effect=reader):
            return fitness_trend.get_pmc(days), reader

    def test_a_steady_athlete_reads_steady_on_every_visible_day(self) -> None:
        # The old 120-day pull started a 90-day chart at fitness 36 and form -33
        # for someone whose true numbers are 70 and 0.
        for days in (90, 180):
            pmc, _ = self._pmc(days)
            self.assertEqual(len(pmc["series"]), days + 1)
            for point in pmc["series"]:
                self.assertAlmostEqual(point["ctl"], 70.0, delta=1.5, msg=point)
                self.assertAlmostEqual(point["atl"], 70.0, delta=0.2, msg=point)
                self.assertAlmostEqual(point["tsb"], 0.0, delta=1.5, msg=point)
            self.assertAlmostEqual(pmc["current"]["tsb"], 0.0, delta=0.3)
            self.assertAlmostEqual(pmc["current"]["ramp_7d"], 0.0, delta=0.2)

    def test_the_pull_reaches_four_time_constants_before_the_chart(self) -> None:
        self.assertEqual(fitness_trend.WARMUP_DAYS, 168)
        pmc, reader = self._pmc(180)
        self.assertEqual(reader.asked, [348])
        self.assertEqual(pmc["series"][0]["date"], "2026-06-16")
        self.assertEqual(pmc["history"], {
            "warmup_days": 168, "lookback_days": 348, "from": "2025-12-30",
            "oldest_fetched": "2025-12-30", "complete": True})
        _, reader = self._pmc(90)
        self.assertEqual(reader.asked, [258])

    def test_form_range_covers_the_28_days_before_today(self) -> None:
        pmc, _ = self._pmc(90)
        past = [p["tsb"] for p in pmc["series"][-29:-1]]
        self.assertEqual(len(past), 28)
        band = pmc["form_range"]
        self.assertEqual((band["min"], band["max"], band["n"]),
                         (round(min(past), 2), round(max(past), 2), 28))

    def test_a_short_history_is_reported_not_hidden(self) -> None:
        pmc, _ = self._pmc(180, history=200)
        self.assertFalse(pmc["history"]["complete"])
        self.assertEqual(pmc["history"]["oldest_fetched"], "2026-05-27")

    def test_days_is_held_to_a_sane_range(self) -> None:
        pmc, reader = self._pmc(100000)
        self.assertEqual(pmc["days"], fitness_trend.MAX_DAYS)
        self.assertEqual(reader.asked, [fitness_trend.MAX_DAYS + fitness_trend.WARMUP_DAYS])
        pmc, _ = self._pmc(0)
        self.assertEqual(pmc["days"], fitness_trend.MIN_DAYS)
        pmc, _ = self._pmc("nonsense")
        self.assertEqual(pmc["days"], 90)

    def test_no_load_data_is_an_error_payload(self) -> None:
        with patch.object(garmin_source, "activity_history", return_value={
                "activities": [], "from": "2026-01-01", "oldest_fetched": None, "complete": True}):
            self.assertIn("error", fitness_trend.get_pmc(90))

    def test_a_dead_garmin_is_not_an_empty_chart(self) -> None:
        with patch.object(garmin_source, "activity_history", side_effect=RuntimeError("down")):
            with self.assertRaises(RuntimeError):
                fitness_trend.get_pmc(90)

    def test_rest_days_and_doubles_are_summed_by_day(self) -> None:
        rows = [
            {"startTimeLocal": "2026-12-13 07:00:00", "activityTrainingLoad": 40},
            {"startTimeLocal": "2026-12-13 17:00:00", "activityTrainingLoad": 25},
            {"startTimeLocal": "2026-12-11 07:00:00", "activityTrainingLoad": 0},
            {"startTimeLocal": "2026-12-10 07:00:00", "activityTrainingLoad": None},
            {"startTimeLocal": "2026-12-09 07:00:00", "activityTrainingLoad": True},
        ]
        with patch.object(garmin_source, "activity_history", return_value={
                "activities": rows, "from": "x", "oldest_fetched": "y", "complete": True}):
            loads, reach = fitness_trend._daily_load(30)
        self.assertEqual(loads, {"2026-12-13": 65.0})
        self.assertEqual(reach, {"from": "x", "oldest_fetched": "y", "complete": True})


if __name__ == "__main__":
    unittest.main()
