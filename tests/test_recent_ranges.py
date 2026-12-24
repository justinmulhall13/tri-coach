"""The range bars on Today: today's marker against the last 28 days."""
from __future__ import annotations

import datetime
import unittest
from unittest.mock import patch

from app import baselines

TODAY = datetime.date(2026, 12, 24)


class RecentRanges(unittest.TestCase):
    def test_spread_is_the_full_span_and_the_middle_half(self) -> None:
        band = baselines.spread([10, 20, 30, 40, 50, 60, 70, 80, 90])
        self.assertEqual(band, {"min": 10, "max": 90, "low": 30, "high": 70, "n": 9})

    def test_a_handful_of_days_draws_no_bar(self) -> None:
        self.assertIsNone(baselines.spread([60] * (baselines.MIN_SAMPLES - 1)))
        self.assertIsNone(baselines.spread([None, None, "x", True]))

    def _ranges(self, rows):
        with patch.object(baselines.config, "local_today", return_value=TODAY), \
                patch.object(baselines.db, "get_wellness", return_value=rows):
            return baselines.recent_ranges()

    def test_today_is_left_out_of_its_own_range(self) -> None:
        rows = [{"date": (TODAY - datetime.timedelta(days=i)).isoformat(),
                 "hrv_ms": 200 if i == 0 else 60 + i} for i in range(11)]
        got = self._ranges(rows)
        self.assertEqual((got["hrv"]["min"], got["hrv"]["max"], got["hrv"]["n"]), (61, 70, 10))
        self.assertTrue(got["hrv"]["higher_better"])
        # Nothing stored for a marker means no range for it, not a zero.
        self.assertNotIn("resting_hr", got)

    def test_no_history_is_an_empty_answer(self) -> None:
        self.assertEqual(self._ranges([]), {"days": 28})


if __name__ == "__main__":
    unittest.main()
