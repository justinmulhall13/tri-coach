"""The 2026-12 review of Coach Steve's triathlon reference.

Thirteen topics a human 70.3 coach covers were added beside the fourteen from
2026-11. These tests pin what was added, that a question reaches the right
topic, and the limits the reference has to keep: the athlete's own rules above
everything, no pace of his set here, no diagnosis, nothing about gut distress in
the new material, sources on record for every new topic, and the night-out half
left exactly as it was.
"""
from __future__ import annotations

import json
import re
import unittest

from app import triathlon_knowledge as tk

NEW_TOPICS = ("testing", "periodisation", "illness", "travel", "open_water", "bike_setup",
              "race_week", "transitions", "contingency", "victoria", "monitoring", "energy",
              "mental")
# Topics from 2026-11 that the 2026-12 review extended from pages it read.
EXTENDED_TOPICS = ("swim", "bike", "run", "recovery")
RACE_ONLY = {"open_water", "bike_setup", "race_week", "transitions", "contingency", "victoria"}
# Keys of the coach context that a topic may point at by name.
CONTEXT_KEYS = {"physio_reference", "fueling_reference", "night_out_check", "plan_adherence",
                "daily_energy"}


def words(key: str, *parts: str) -> str:
    topic = tk.TOPICS[key]
    return " ".join(line for part in (parts or ("pros", "research", "for_him", "do_not"))
                    for line in topic[part])


def first(text: str, **kwargs) -> str | None:
    found = tk.topics_for(text, **kwargs)
    return found[0] if found else None


class ReviewTests(unittest.TestCase):
    def test_the_review_is_dated_december_2026(self) -> None:
        self.assertEqual(tk.REVIEWED, "2026-12")
        self.assertEqual(tk.context_for("how do I test my FTP")["reviewed"], "2026-12")
        self.assertIn("2026-12", tk.__doc__)

    def test_every_new_topic_exists_in_the_shared_shape(self) -> None:
        for key in NEW_TOPICS:
            topic = tk.TOPICS[key]
            self.assertEqual(set(topic),
                             {"title", "evidence", "pros", "research", "for_him", "do_not"}, key)
            self.assertTrue(topic["pros"], key)
            self.assertGreaterEqual(len(topic["for_him"]), 4, key)
            self.assertGreaterEqual(len(topic["do_not"]), 2, key)

    def test_every_new_or_extended_topic_has_the_pages_it_was_read_from(self) -> None:
        for key in NEW_TOPICS + EXTENDED_TOPICS:
            self.assertIn(key, tk.SOURCES, key)
            self.assertTrue(tk.SOURCES[key], key)
        self.assertLessEqual(set(tk.SOURCES), set(tk.TOPICS))
        for key, urls in tk.SOURCES.items():
            self.assertEqual(len(urls), len(set(urls)), key)
            for url in urls:
                self.assertRegex(url, r"^https://[a-z0-9.-]+\.[a-z]{2,}/\S*$", key)

    def test_the_sources_never_reach_the_model(self) -> None:
        context = tk.context_for("what's the Victoria course like and how cold is the lake")
        self.assertEqual(set(context), {"reviewed", "how_to_use", "topics"})
        self.assertNotIn("http", json.dumps(context))
        self.assertNotIn("http", json.dumps(tk.TOPICS))

    def test_a_name_in_backticks_is_a_real_context_key(self) -> None:
        named = set(re.findall(r"`([a-z_]+)`", json.dumps(tk.TOPICS)))
        self.assertLessEqual(named, CONTEXT_KEYS)

    def test_only_rules_the_coach_prompt_has_are_cited(self) -> None:
        cited = {int(n) for n in re.findall(r"\brule (\d+)", json.dumps(tk.TOPICS))}
        self.assertTrue(cited)
        self.assertLessEqual(cited, set(range(1, 13)))

    def test_plain_copy(self) -> None:
        text = json.dumps([tk.TOPICS[key] for key in NEW_TOPICS], ensure_ascii=False)
        self.assertNotIn("—", text)
        self.assertNotIn("–", text)
        self.assertNotIn("TODO", text)


class RoutingTests(unittest.TestCase):
    CASES = (
        ("how do I test my FTP", "testing"),
        ("should I do a ramp test on the peloton", "testing"),
        ("how do I set my heart rate zones", "testing"),
        ("what's my threshold pace", "testing"),
        ("do I need a 20 minute test", "testing"),
        ("what's a good ramp rate", "periodisation"),
        ("my CTL jumped 10 this week", "periodisation"),
        ("do I really need the recovery week", "periodisation"),
        ("how fast can I build volume", "periodisation"),
        ("I was sick all week, how do I come back", "illness"),
        ("I've got a fever, can I train", "illness"),
        ("I have a sore throat and a runny nose", "illness"),
        ("I caught a cold", "illness"),
        ("still ill today", "illness"),
        ("I'm flying to Vancouver on Thursday", "travel"),
        ("I'm travelling for reading week, what do I do about training", "travel"),
        ("how do I sight in open water", "open_water"),
        ("what are the wetsuit rules", "open_water"),
        ("how do I draft in the swim", "open_water"),
        ("should I buy an aero helmet", "bike_setup"),
        ("why are my watts lower outside", "bike_setup"),
        ("my peloton ftp is 288, what do I ride outdoors", "bike_setup"),
        ("what intensity factor should I ride at", "bike"),
        ("what heart rate should I hold on the bike", "bike"),
        ("how do I run off the bike", "run"),
        ("how long should my long run be", "run"),
        ("my heart rate drifts on long runs", "run"),
        ("what time should I get up race morning", "race_week"),
        ("what should I pack for the race", "race_week"),
        ("talk me through T1", "transitions"),
        ("how do I set up transition", "transitions"),
        ("what if I get a flat", "contingency"),
        ("what if my goggles get kicked off", "contingency"),
        ("what's plan b if the swim is cancelled", "contingency"),
        ("what's the Victoria course like", "victoria"),
        ("how hilly is the bike course", "victoria"),
        ("how cold is the lake", "victoria"),
        ("what should I wear for the race", "victoria"),
        ("my HRV is low today", "monitoring"),
        ("resting heart rate is up 6 beats", "monitoring"),
        ("I feel like I'm overtraining", "monitoring"),
        ("should I lose weight for the race", "energy"),
        ("am I eating enough", "energy"),
        ("I'm nervous about the swim", "mental"),
        ("I can't be bothered to train", "mental"),
        ("how do I stay focused in the race", "mental"),
    )

    def test_a_question_reaches_its_topic_first(self) -> None:
        for text, topic in self.CASES:
            self.assertEqual(first(text), topic, text)

    def test_every_new_topic_is_reached_by_some_question(self) -> None:
        self.assertEqual({topic for _, topic in self.CASES} & set(NEW_TOPICS), set(NEW_TOPICS))

    def test_questions_that_touch_two_topics_carry_both(self) -> None:
        self.assertEqual(tk.topics_for("what do I do race week"), ["taper", "race_week"])
        self.assertEqual(tk.topics_for("is it a wetsuit swim in Victoria"),
                         ["victoria", "open_water"])
        self.assertLessEqual({"energy", "monitoring"},
                             set(tk.topics_for("I'm tired all the time and I've lost weight")))
        self.assertLessEqual({"contingency", "mental"},
                             set(tk.topics_for("I panic at the swim start")))
        self.assertIn("testing", tk.topics_for("when should I retest my CSS"))
        self.assertIn("victoria", tk.topics_for("what's the weather usually like on race day"))
        self.assertEqual(tk.topics_for("what should I eat before the long ride")[0], "fuel")

    def test_the_same_words_about_something_else_route_nowhere(self) -> None:
        for text in (
            "I have a test on friday at school",
            "I've got an exam tomorrow",
            "can I do the test this week",
            "that was a sick ride",
            "feeling sick of this weather",
            "it was a cold morning ride",
            "over the course of the week I felt better",
            "what do I wear on the bike if it's cold",
            "the weather is bad, can I move the ride",
            "do I get a penalty for drafting",
            "move my swim to Tuesday",
            "give me this week's plan",
            "my legs are dead",
            "log 2 eggs",
        ):
            self.assertEqual(tk.topics_for(text), [], text)

    def test_a_missed_session_is_recovery_and_an_illness_is_illness(self) -> None:
        self.assertEqual(tk.topics_for("I missed three swims this week"), ["recovery"])
        self.assertEqual(tk.topics_for("I have a cold, can I still do my easy run"), ["illness"])
        both = tk.topics_for("I was sick and missed my long run, should I make it up")
        self.assertLessEqual({"illness", "recovery"}, set(both))

    def test_race_only_topics_need_a_triathlon(self) -> None:
        self.assertLessEqual(RACE_ONLY, tk.TRI_ONLY)
        for text, topic in self.CASES:
            found = tk.topics_for(text, mode="MARATHON")
            if topic in tk.TRI_ONLY:
                self.assertNotIn(topic, found, text)
            elif topic in NEW_TOPICS:
                self.assertEqual(found[0], topic, text)
        self.assertEqual(tk.topics_for("what's the Victoria course like", mode="MARATHON"), [])
        self.assertIsNone(tk.context_for("talk me through T1", mode="MARATHON"))

    def test_the_limit_still_holds_with_twenty_seven_topics(self) -> None:
        text = ("I'm sick, flying thursday, nervous, my HRV is low, how do I test my FTP, "
                "what's the Victoria course like and what if I get a flat")
        self.assertEqual(len(tk.topics_for(text)), 3)
        self.assertEqual(len(tk.context_for(text)["topics"]), 3)
        self.assertEqual(len(tk.topics_for(text, limit=5)), 5)
        json.dumps(tk.context_for(text))


class HisRulesComeFirstTests(unittest.TestCase):
    """Nothing in the reference outranks what the athlete chose."""

    def test_no_pace_of_his_is_written_into_the_reference(self) -> None:
        text = json.dumps(tk.TOPICS)
        self.assertIsNone(re.search(r"\d:\d\d", text))               # no 4:41/km, no 1:57/100
        self.assertIsNone(re.search(r"\d\s*(?:min|s|sec)\s*/\s*(?:km|100)", text))
        self.assertIsNone(re.search(r"\b\d{3}\s*(?:W|watts)\b", text))   # nor a power target

    def test_a_test_or_a_course_never_sets_a_race_pace_faster_than_his_goal(self) -> None:
        self.assertIn("never sets a race pace faster than the goal he chose",
                      words("testing", "for_him"))
        self.assertIn("His race swim pace stays the goal he chose", words("swim", "for_him"))
        self.assertIn("Race swim pace is the goal he chose", words("open_water", "for_him"))
        self.assertIn("his goal split is the target, not a time to beat", words("bike", "for_him"))
        self.assertIn("paced to his goal split and no faster", words("run", "for_him"))
        self.assertIn("runs to his goal split", words("victoria", "for_him"))
        self.assertIn("the goal he chose", words("contingency", "for_him"))
        for key in tk.TOPICS:
            self.assertNotRegex(words(key).lower(),
                                r"faster than (?:his |the )?goal (?:pace|split|time)\b(?! and)|"
                                r"beat (?:his|the) goal|raise (?:his|the) goal", key)

    def test_his_contract_outranks_a_tested_zone_and_a_coachs_range(self) -> None:
        self.assertIn("the contract wins", words("testing", "for_him"))
        self.assertIn("Never invent a threshold", words("testing", "for_him"))
        self.assertIn("The heart-rate cap in his contract is what he rides to",
                      words("bike", "for_him"))
        self.assertIn("does not go outside", words("bike_setup", "for_him"))      # rule 7
        self.assertIn("Carrying Peloton watts to an outdoor ride", words("bike_setup", "do_not"))
        self.assertIn("Run volume keeps its own cap", words("periodisation", "for_him"))  # rule 8
        self.assertIn("His fuelling numbers govern", words("race_week", "for_him"))
        self.assertIn("His own rules", tk.HOW_TO_USE)

    def test_his_run_stays_one_continuous_block(self) -> None:
        self.assertIn("one continuous", words("run", "for_him"))
        self.assertIn("run-walk", words("run", "do_not"))

    def test_the_swim_is_still_protected(self) -> None:
        recovery = words("recovery", "for_him")
        self.assertIn("rebooked inside the same week", recovery)
        self.assertIn("`plan_adherence`", recovery)
        self.assertIn("three swims", words("periodisation", "for_him"))
        self.assertIn("Never invent his CSS", words("swim", "for_him"))


class SafetyTests(unittest.TestCase):
    def test_no_diagnosis_is_named(self) -> None:
        text = json.dumps(tk.TOPICS).lower()
        for name in ("impingement", "tendinopathy", "tendinitis", "tendonitis", "bursitis",
                     "plantar fasciitis", "shin splints", "runner's knee", "it band",
                     "stress reaction", "myocarditis", "bronchitis", "pneumonia",
                     "mononucleosis", "overtraining syndrome", "eating disorder",
                     "hypogonadism", "osteoporosis"):
            self.assertNotIn(name, text, name)
        self.assertIn("Naming what he has", words("illness", "do_not"))
        self.assertIn("Diagnosing", words("energy", "do_not"))
        self.assertIn("Do not name a condition", words("energy", "for_him"))

    def test_where_coaching_ends_a_doctor_is_named(self) -> None:
        self.assertIn("see a doctor", words("illness", "for_him"))
        self.assertIn("sports doctor", words("energy", "for_him"))
        self.assertIn("someone qualified", words("mental", "for_him"))
        self.assertIn("medical team", words("contingency", "pros"))
        self.assertIn("doctor's call", words("travel", "do_not"))

    def test_illness_with_fever_chest_or_aches_stops_training(self) -> None:
        illness = words("illness", "for_him")
        self.assertIn("Fever, chest symptoms or body aches: no training", illness)
        self.assertIn("A head cold allows easy work only", words("illness", "pros"))
        self.assertIn("are not made up", illness)

    def test_the_new_topics_carry_no_gut_distress_material(self) -> None:
        text = json.dumps([tk.TOPICS[key] for key in NEW_TOPICS]).lower()
        for word in ("gut", "stomach", "nausea", "vomit", "diarrh", "bloat", "gastro",
                     "gi distress", "gi trouble", "toilet", "bathroom"):
            self.assertNotIn(word, text, word)

    def test_no_weight_is_chased_and_no_dose_is_worked_out(self) -> None:
        self.assertIn("race weight", words("energy", "do_not"))
        self.assertIn("Weight loss is not a goal", words("energy", "for_him"))
        self.assertIn("body weight that is not on record", words("race_week", "do_not"))
        self.assertIsNone(re.search(r"\bkcal\b|\bcalories a day\b", words("energy")))


class DecisionRuleTests(unittest.TestCase):
    """Each topic gives a number or a rule the coach can act on, not a mood."""

    def test_testing(self) -> None:
        text = words("testing")
        for needle in ("30-minute", "last 20 minutes", "75%", "95% of a 20-minute",
                       "400 and 200", "five to", "four to six weeks", "six to",
                       "three to four weeks away", "end of a recovery week",
                       "none in the last eight weeks"):
            self.assertIn(needle, text, needle)
        self.assertIn("Testing in the taper or in race week", text)

    def test_building_the_block(self) -> None:
        text = words("periodisation")
        for needle in ("5 to 8 points a week", "Above 8", "10 or more", "Every fourth week",
                       "about 30%", "two to five weeks", "68%", "pyramidal", "polarized",
                       "hold the next week flat", "the order of what stays"):
            self.assertIn(needle, text, needle)

    def test_missed_sessions_scale_with_the_gap(self) -> None:
        text = words("recovery")
        for needle in ("One or two days", "Three to seven days", "half to three quarters",
                       "Ten to fourteen days", "never doubled", "Two missed key sessions"):
            self.assertIn(needle, text, needle)

    def test_illness_and_travel(self) -> None:
        illness = words("illness")
        for needle in ("10 to 15 minutes", "24 hours free of fever", "7 to 14 days",
                       "two or three easy days", "ten days"):
            self.assertIn(needle, illness, needle)
        travel = words("travel")
        for needle in ("three time zones", "half a day per zone flying west",
                       "full day per zone flying east", "local morning", "Never assume where"):
            self.assertIn(needle, travel, needle)

    def test_swim_and_open_water(self) -> None:
        swim = words("swim")
        for needle in ("20 x 100 on 15 seconds", "crossing the centre line", "closed-fist",
                       "One fault at a time", "400 time minus the 200 time"):
            self.assertIn(needle, swim, needle)
        water = words("open_water")
        for needle in ("lift, look, breathe", "every six strokes", "almost half the benefit",
                       "24.5 C", "below 16 C", "5 mm", "race morning", "ten-minute jog"):
            self.assertIn(needle, water, needle)

    def test_bike_and_run(self) -> None:
        bike = words("bike")
        for needle in ("72 to 85% of threshold power", "88 to 95% of threshold heart rate",
                       "6 to 7 out of 10", "1.05", "5 to 15%", "never watts"):
            self.assertIn(needle, bike, needle)
        setup = words("bike_setup")
        for needle in ("85%", "134 seconds", "20 to 30 watts", "10 watts", "Nothing new in race "
                       "week"):
            self.assertIn(needle, setup, needle)
        run = words("run")
        for needle in ("under about 5%", "15 minutes with 5 minutes easy", "20 and then 25",
                       "four fifths", "no sprint out of T2"):
            self.assertIn(needle, run, needle)

    def test_race_week_transitions_and_plan_b(self) -> None:
        week = words("race_week")
        for needle in ("three to four hours before the start", "an hour before it closes",
                       "45 minutes out", "The last 14 days", "a day per zone flying east"):
            self.assertIn(needle, week, needle)
        transitions = words("transitions")
        for needle in ("T1 in order", "T2 in order", "helmet on and buckled", "mount line",
                       "dismount line", "elastic laces", "athlete guide outranks"):
            self.assertIn(needle, transitions, needle)
        plan_b = words("contingency")
        for needle in ("under five minutes", "roll onto the back", "risks disqualification",
                       "walk a few minutes", "Three layers", "One problem, one fix"):
            self.assertIn(needle, plan_b, needle)

    def test_reading_recovery_energy_and_the_head(self) -> None:
        monitoring = words("monitoring")
        for needle in ("7-day average", "half a standard deviation", "Four or five readings",
                       "One odd night is not", "go as planned, go easy, or rest"):
            self.assertIn(needle, monitoring, needle)
        energy = words("energy")
        for needle in ("2023 IOC consensus", "sex drive", "three times higher",
                       "Two or more of those together", "`daily_energy`"):
            self.assertIn(needle, energy, needle)
        mental = words("mental")
        for needle in ("two thirds to", "four of five studies", "cue phrases",
                       "No pep talk", "lasts for weeks"):
            self.assertIn(needle, mental, needle)


class VictoriaTests(unittest.TestCase):
    def test_every_course_fact_carries_the_year_it_was_written(self) -> None:
        for line in tk.TOPICS["victoria"]["pros"]:
            self.assertRegex(line, r"\b20[12]\d\b", line[:40])

    def test_the_date_and_distances_match_the_event(self) -> None:
        facts = words("victoria", "pros")
        for needle in ("Sunday 30 May 2027", "Elk Lake", "1.9 km", "90 km", "21.1 km",
                       "rolling start", "Willis Point Road", "2.5 km", "two laps",
                       "14 to 15 C", "19 C", "heavy rain"):
            self.assertIn(needle, facts, needle)

    def test_the_athlete_guide_outranks_it_and_nothing_is_forecast(self) -> None:
        topic = tk.TOPICS["victoria"]
        self.assertIn("athlete guide outranks every line", topic["evidence"])
        self.assertIn("read the current athlete guide", words("victoria", "for_him"))
        self.assertIn("only while Victoria is the race in his plan", words("victoria", "for_him"))
        do_not = words("victoria", "do_not")
        self.assertIn("as a forecast", do_not)
        self.assertIn("elevation figure", do_not)
        self.assertIsNone(re.search(r"\d[\d,]* ?m(?:etres)? of (?:climbing|elevation|gain)",
                                    words("victoria")))

    def test_it_is_a_cool_race_and_heat_work_is_not_the_default(self) -> None:
        self.assertIn("Heat preparation by default", words("victoria", "do_not"))
        self.assertIn("usually mild", words("heat", "for_him"))


class NightOutUntouchedTests(unittest.TestCase):
    """The review changed the reference only. The night-out check keeps its rules."""

    def test_the_windows_and_verdicts_are_the_ones_from_november(self) -> None:
        self.assertEqual(tk.RACE_WINDOW_DAYS, 14)
        self.assertEqual(tk.PEAK_WINDOW_DAYS, 28)
        self.assertEqual(tk.STRICT_PHASES, frozenset({"build", "specific", "peak", "taper"}))
        self.assertEqual(tk.VERDICTS,
                         ("hard_no", "not_this_night", "go_and_move", "go", "celebrate"))
        self.assertEqual((tk.LONG_RUN_MIN, tk.LONG_RIDE_MIN), (90, 150))

    def test_new_routes_do_not_swallow_a_night_out(self) -> None:
        self.assertEqual(tk.topics_for("can I go out friday"), ["alcohol"])
        self.assertTrue(tk.is_night_out_query("party saturday, ok?"))
        self.assertFalse(tk.is_night_out_query("I'm travelling for reading week"))
        self.assertFalse(tk.is_night_out_query("I've got a fever, can I train"))
        self.assertFalse(tk.mentions_alcohol("what should I drink on the bike leg"))


if __name__ == "__main__":
    unittest.main()
