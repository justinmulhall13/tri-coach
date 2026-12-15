from __future__ import annotations

import unittest

from app import web_lookup


class _Citation:
    def __init__(self, title: str, url: str):
        self.title = title
        self.url = url


class _Block:
    type = "text"

    def __init__(self, text: str, citations=()):
        self.text = text
        self.citations = list(citations)


class _Message:
    def __init__(self, content):
        self.content = content


class _SearchResult:
    def __init__(self, title: str, url: str):
        self.title = title
        self.url = url


class _SearchBlock:
    type = "web_search_tool_result"

    def __init__(self, content):
        self.content = content


class WebLookupTests(unittest.TestCase):
    def test_explicit_lookup_and_event_switch_enable_search(self) -> None:
        self.assertTrue(web_lookup.should_enable("Look up the official marathon course"))
        self.assertTrue(web_lookup.should_enable("switch to Toronto Waterfront Marathon"))
        self.assertTrue(web_lookup.should_enable(
            "change my goal to the Chicago marathon and find the date"))
        self.assertTrue(web_lookup.should_enable(
            "start training for the Victoria half marathon"))
        self.assertTrue(web_lookup.should_enable("make Ironman Canada my race"))
        self.assertFalse(web_lookup.should_enable("How should I pace today's easy run?"))
        self.assertTrue(web_lookup.should_enable("Suggest a high protein dinner recipe"))
        self.assertTrue(web_lookup.should_enable("Is this shoe worth buying?"))

    def test_a_topic_word_alone_never_enables_search(self) -> None:
        for message in ("What's my schedule this week?", "How was my latest run?",
                        "What gear should I use on the hills?", "Are my shoes done?",
                        "What's the price of skipping a swim?",
                        "What is the race course like on the bike?",
                        "When is the race date?", ""):
            self.assertFalse(web_lookup.should_enable(message), message)

    def test_event_facts_are_searched_only_while_a_switch_is_staged(self) -> None:
        question = "What is the race date and course?"
        self.assertFalse(web_lookup.should_enable(question))
        self.assertTrue(web_lookup.should_enable(question, switch_pending=True))
        self.assertTrue(web_lookup.should_enable(question, switch_pending=lambda: True))
        self.assertFalse(web_lookup.should_enable(question, switch_pending=lambda: None))

        def unreadable() -> bool:
            raise RuntimeError("profile table locked")
        self.assertFalse(web_lookup.should_enable(question, switch_pending=unreadable))

    def test_the_pending_lookup_is_not_paid_for_on_an_ordinary_turn(self) -> None:
        calls = []
        web_lookup.should_enable("How should I pace today's easy run?",
                                 switch_pending=lambda: calls.append(1) or True)
        web_lookup.should_enable("Look up the official course",
                                 switch_pending=lambda: calls.append(1) or True)
        self.assertEqual(calls, [])

    def test_only_cited_pages_are_listed_and_at_most_three(self) -> None:
        cited = [_Citation(f"Page {i}", f"https://example.test/{i}") for i in range(5)]
        message = _Message([
            _SearchBlock([_SearchResult(f"Raw {i}", f"https://raw.test/{i}") for i in range(30)]),
            _Block("The race is on October 18.", cited),
        ])
        rendered = web_lookup.text_with_citations(message)
        self.assertEqual(rendered.count("]("), web_lookup.MAX_VISIBLE_SOURCES)
        self.assertEqual(web_lookup.MAX_VISIBLE_SOURCES, 3)
        self.assertNotIn("raw.test", rendered)
        self.assertEqual(len(web_lookup.citation_sources(message, include_raw=False)), 5)
        self.assertEqual(len(web_lookup.citation_sources(message)), 35)

    def test_history_keeps_the_answer_without_the_link_tail(self) -> None:
        message = _Message([_Block("The race is on October 18.", [
            _Citation("Official race site", "https://example.test/race")])])
        rendered = web_lookup.text_with_citations(message)
        self.assertEqual(web_lookup.without_sources(rendered), "The race is on October 18.")
        plain = "Sources: I checked the plan.\n\nNothing to change."
        self.assertEqual(web_lookup.without_sources(plain), plain)
        self.assertEqual(web_lookup.without_sources(""), "")

    def test_search_is_bounded_and_localized(self) -> None:
        tool = web_lookup.tool_definition()
        self.assertEqual(tool["type"], "web_search_20260209")
        self.assertEqual(web_lookup.tool_definition(dynamic=False)["type"],
                         "web_search_20250305")
        self.assertEqual(tool["max_uses"], 3)
        self.assertEqual(tool["user_location"]["timezone"], "America/Vancouver")

    def test_citation_links_are_not_dropped_from_visible_reply(self) -> None:
        message = _Message([
            _Block("The official date is October 18, 2026.", [
                _Citation("Official race site", "https://example.test/race"),
            ]),
            _Block("", [_Citation("Duplicate", "https://example.test/race")]),
        ])
        rendered = web_lookup.text_with_citations(message)
        self.assertIn("October 18, 2026", rendered)
        self.assertEqual(rendered.count("https://example.test/race"), 1)
        self.assertEqual(web_lookup.citation_sources(message), [{
            "title": "Official race site", "url": "https://example.test/race",
        }])

    def test_raw_search_results_survive_a_response_that_ends_before_prose(self) -> None:
        message = _Message([_SearchBlock([
            _SearchResult("Recipe", "https://example.test/recipe"),
        ])])
        self.assertEqual(web_lookup.citation_sources(message), [{
            "title": "Recipe", "url": "https://example.test/recipe",
        }])


if __name__ == "__main__":
    unittest.main()
