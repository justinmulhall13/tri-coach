"""Metric readouts belong on Stats, never as chips on Home or a strip in Coach replies."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = (ROOT / "static" / "index.html").read_text()


def _home() -> str:
    m = re.search(r'<main id="main">.*?</main>', PAGE, re.S)
    return m.group(0) if m else ""


class MetricStripTests(unittest.TestCase):
    def test_coach_prompt_bans_status_strips(self):
        from app import coach
        self.assertIn("Never write a status strip", coach._SYSTEM)
        self.assertIn("Stats tab", coach._SYSTEM)

    def test_ramp_is_on_stats(self):
        self.assertIn('id="pmc-ramp"', PAGE)
        self.assertIn("cur.ramp_7d", PAGE)

    def test_home_has_no_adherence_or_ramp_chips(self):
        home = _home()
        self.assertTrue(home, "home view markup not found")
        self.assertNotRegex(home.lower(), r"adherence|\bramp\b|pmc-ramp")


if __name__ == "__main__":
    unittest.main()
