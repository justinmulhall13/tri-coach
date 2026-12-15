"""How one coach turn is routed, sent and finished.

Pins the review fixes that sit around the model call:
- a question that merely contains "what" and "race" reaches the coach
- an ordinary reply is not replaced by event-switch boilerplate
- the second "where is the block" call fires on an instruction or a claim, not a topic word
- the stored history is the cached prefix and the live context stays outside it
- a paused web-search turn is resumed, never shown half finished
- the nightly review marks itself written; dead meta writes are gone
"""
from __future__ import annotations

import datetime
import inspect
import json
import pathlib
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app import coach, config, db, nudges, triathlon_knowledge

_TODAY = datetime.date(2026, 8, 17)


def _text(text: str, stop_reason: str = "end_turn", **extra) -> SimpleNamespace:
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)],
                           model="test-model", stop_reason=stop_reason, **extra)


class _Stream:
    def __init__(self, msg: SimpleNamespace) -> None:
        self._msg = msg
        self.text_stream = [getattr(b, "text", "") for b in msg.content]

    def __enter__(self) -> "_Stream":
        return self

    def __exit__(self, *exc) -> None:
        return None

    def get_final_message(self) -> SimpleNamespace:
        return self._msg


class _Client:
    """Stands in for the Anthropic client and records each request."""

    def __init__(self, *replies: SimpleNamespace) -> None:
        self._replies = list(replies)
        self.requests: list[dict] = []
        self.messages = SimpleNamespace(stream=self._stream)

    def _stream(self, **kwargs) -> _Stream:
        self.requests.append(kwargs)
        return _Stream(self._replies.pop(0))


class _DbCase(unittest.TestCase):
    def setUp(self) -> None:
        clock = patch.object(config, "local_today", return_value=_TODAY)
        clock.start()
        self.addCleanup(clock.stop)
        self._old_path, self._old_local = db._DB_PATH, db._local
        self._tmp = tempfile.TemporaryDirectory()
        db._DB_PATH = pathlib.Path(self._tmp.name) / "turns.db"
        db._local = threading.local()
        for date, title in (("2026-08-17", "Easy run"), ("2026-08-18", "Threshold run"),
                            ("2026-08-19", "Easy swim")):
            db.upsert_plan_day({
                "date": date, "week_index": 0, "phase": "build", "discipline": "run",
                "title": title, "structure": {"warmup": "", "main": title, "cooldown": ""},
                "duration_min": 45, "intensity": "Z2", "tsb_target": 10, "why": "base",
                "is_rest": False, "source": "seed", "start_time": "07:00"})

    def tearDown(self) -> None:
        connection = getattr(db._local, "conn", None)
        if connection is not None:
            connection.close()
        db._DB_PATH, db._local = self._old_path, self._old_local
        self._tmp.cleanup()

    def _events(self, client: _Client, message: str) -> list[dict]:
        with (patch.object(coach, "_anthropic_client", return_value=client),
              patch.object(coach, "_key_error", return_value=None),
              patch.object(coach, "_prepare_chat",
                           return_value=("2026-08-17", [{"role": "user", "content": message}]))):
            return list(coach.chat_events(message))


class StatusQuestionTests(_DbCase):
    def test_a_status_question_is_still_answered_from_the_saved_profile(self) -> None:
        for question in ("what mode am I in?", "Which event am I training for?",
                         "what am I training for", "current mode", "What's my current event?"):
            result = coach._explicit_mode_switch(question)
            self.assertIsNotNone(result, question)
            self.assertEqual(result["model"], "deterministic-policy")

    def test_a_training_question_about_the_race_reaches_the_coach(self) -> None:
        for question in ("What pace should I hold on the race run?",
                         "what should I eat the morning of the race",
                         "Which shoes for the race?", "What's my race plan for the bike?",
                         "which wetsuit should I race in",
                         "What mode should the watch be in for the swim?"):
            self.assertIsNone(coach._explicit_mode_switch(question), question)


class SwitchClaimGuardTests(_DbCase):
    _BOILERPLATE = "The event switch is not active yet"

    def _reply(self, user: str, text: str) -> str:
        return coach._finish_chat(user, "2026-08-17", _text(text))["reply"]

    def test_ordinary_coaching_is_left_alone(self) -> None:
        for text in ("Thursday is now active recovery, 30 min spin.",
                     "You're in recovery mode this week, so keep it easy.",
                     "Easy mode now until Saturday.",
                     "Strength is now Friday.",
                     "I've switched you to the bike on Thursday."):
            reply = self._reply("my legs are wrecked", text)
            self.assertNotIn(self._BOILERPLATE, reply, text)
            self.assertIn(text.split(",")[0], reply)

    def test_a_claim_that_names_a_mode_is_always_replaced(self) -> None:
        for text in ("MARATHON is now active.", "You are now in TRIATHLON mode.",
                     "The event switch is complete."):
            reply = self._reply("great", text)
            self.assertIn(self._BOILERPLATE, reply, text)
            # Nothing is staged, so the replacement must not say that something is.
            self.assertIn("no new profile is saved", reply)

    def test_loose_wording_counts_while_a_switch_is_in_play(self) -> None:
        text = "All set, it is now active."
        self.assertNotIn(self._BOILERPLATE, self._reply("thanks", text))
        with patch.object(coach.db, "get_pending_event_profile",
                          return_value={"event_name": "Marathon"}):
            reply = self._reply("thanks", text)
        self.assertIn(self._BOILERPLATE, reply)
        self.assertIn("saved the profile as pending", reply)


class FollowupTriggerTests(unittest.TestCase):
    def test_an_instruction_or_a_claim_asks_for_the_block(self) -> None:
        for user, reply in (
                ("I'm sick, skip tomorrow", "Rest up."),
                ("How was my week?", "I've moved Thursday's run to Friday."),
                ("Move my swim to Friday", "Sure."),
                ("can't run today, knee", "Ok."),
                ("I need a rest day", "Take it."),
                ("make tomorrow easier", "Ok."),
                ("legs are wrecked", "Thursday is now active recovery, 30 min spin."),
                ("ok", "I'll cut Thursday to 30 minutes.")):
            self.assertTrue(coach._needs_block_followup(user, reply), (user, reply))

    def test_a_topic_word_alone_does_not(self) -> None:
        for user, reply in (
                ("How was my swim?", "Solid pacing."),
                ("Why did my run feel harder than usual today?", "Heat and a short night."),
                ("How much longer should my long ride get before the race?", "About 3 hours."),
                ("my legs are sore, is that normal after yesterday?", "Yes."),
                ("Is it bad that I missed my swim yesterday?", "One miss is a slip."),
                ("what should I eat instead of gels", "Chews work."),
                ("ok", "Your pace is now a touch quicker than last month."),
                ("should I switch to a new wetsuit", "No."),
                ("did I skip too much", "No.")):
            self.assertFalse(coach._needs_block_followup(user, reply), (user, reply))

    def test_a_reply_that_already_carries_a_block_is_never_chased(self) -> None:
        self.assertFalse(coach._needs_block_followup(
            "skip tomorrow", 'Done.\n```adjustment\n{"date":"2026-08-18"}\n```'))

    def test_the_followup_is_a_small_low_effort_call_and_returns_every_block(self) -> None:
        both = ('```adjustment\n{"date":"2026-08-18","title":"A"}\n```\nand\n'
                '```adjustment\n{"date":"2026-08-19","title":"B"}\n```')
        client = _Client(_text(both))
        with patch.object(coach.coaching_contract, "system_prompt", return_value=""):
            out = coach._followup_block(client, [{"role": "user", "content": "swap them"}],
                                        "I've swapped Tuesday and Wednesday.")
        self.assertEqual(out.count("```adjustment"), 2)
        request = client.requests[0]
        self.assertEqual(request["output_config"], {"effort": "low"})
        self.assertEqual(request["max_tokens"], 16000)
        self.assertEqual(request["messages"][-2]["role"], "assistant")
        self.assertIn("NONE", request["messages"][-1]["content"])

    def test_none_or_a_failed_call_leaves_the_reply_alone(self) -> None:
        with patch.object(coach.coaching_contract, "system_prompt", return_value=""):
            self.assertEqual(coach._followup_block(_Client(_text("NONE")), [], "x"), "")
        broken = SimpleNamespace(messages=SimpleNamespace(
            stream=lambda **_: (_ for _ in ()).throw(RuntimeError("down"))))
        self.assertEqual(coach._followup_block(broken, [], "x"), "")


class ChatLoopTests(_DbCase):
    def test_a_claimed_change_is_chased_and_both_blocks_apply(self) -> None:
        blocks = "\n".join(
            "```adjustment\n" + json.dumps({"date": date, "title": title, "discipline": "run",
                                            "duration_min": 40}) + "\n```"
            for date, title in (("2026-08-18", "Easy run B"), ("2026-08-19", "Threshold B")))
        client = _Client(_text("I've swapped Tuesday's run and Wednesday's run."), _text(blocks))
        events = self._events(client, "How should the week look?")
        result = events[-1]["result"]
        self.assertTrue(result["applied_change"]["ok"])
        self.assertEqual(db.get_plan_day("2026-08-18")["title"], "Easy run B")
        self.assertEqual(db.get_plan_day("2026-08-19")["title"], "Threshold B")
        self.assertEqual(len(client.requests), 2)
        self.assertEqual(client.requests[1]["output_config"], {"effort": "low"})
        self.assertIn({"type": "status", "message": "Updating your plan"}, events)

    def test_a_plain_question_makes_one_call(self) -> None:
        client = _Client(_text("Heat and a short night. Nothing to change."))
        events = self._events(client, "Why did my run feel harder than usual today?")
        self.assertEqual(len(client.requests), 1)
        self.assertEqual(events[-1]["result"]["applied_change"], {})

    def test_a_refused_block_gets_one_repair_round(self) -> None:
        bad = '```adjustment\n{"date":"2026-08-10","title":"Easy run","discipline":"run"}\n```'
        good = ('```adjustment\n{"date":"2026-08-18","title":"Easy run (moved)",'
                '"discipline":"run","duration_min":40}\n```')
        client = _Client(_text("Tomorrow is easy now.\n" + bad), _text(good))
        events = self._events(client, "hello")
        result = events[-1]["result"]
        self.assertTrue(result["applied_change"]["ok"])
        self.assertEqual(db.get_plan_day("2026-08-18")["title"], "Easy run (moved)")
        self.assertIn("Tomorrow is easy now.", result["reply"])
        self.assertNotIn("did not save", result["reply"])
        self.assertIn("already passed", client.requests[1]["messages"][-1]["content"])

    def test_a_repair_that_does_not_come_back_keeps_the_answer(self) -> None:
        bad = '```adjustment\n{"date":"2026-08-10","title":"Easy run","discipline":"run"}\n```'
        client = _Client(_text("Tomorrow is easy now.\n" + bad), _text("NONE"))
        result = self._events(client, "hello")[-1]["result"]
        self.assertFalse(result["applied_change"]["ok"])
        self.assertIn("Tomorrow is easy now.", result["reply"])
        self.assertIn("That change did not save", result["reply"])
        self.assertEqual(len(client.requests), 2)

    def test_a_paused_search_turn_is_resumed_in_its_container(self) -> None:
        first = _text("The race is on ", "pause_turn", container=SimpleNamespace(id="ctr_1"))
        second = _text("October 18.", "end_turn")
        client = _Client(first, second)
        events = self._events(client, "Look up the official race date")
        self.assertEqual(len(client.requests), 2)
        resumed = client.requests[1]
        self.assertEqual(resumed["messages"][-1], {"role": "assistant", "content": first.content})
        self.assertEqual(resumed["container"], "ctr_1")
        self.assertNotIn("container", client.requests[0])
        self.assertEqual(events[-1]["result"]["reply"], "The race is on October 18.")
        self.assertIn({"type": "status", "message": "Still checking sources"}, events)

    def test_resumes_are_capped(self) -> None:
        pauses = [_text(f"part {i} ", "pause_turn") for i in range(coach._MAX_PAUSE_RESUMES + 1)]
        client = _Client(*pauses)
        events = self._events(client, "Look up the official race date")
        self.assertEqual(len(client.requests), coach._MAX_PAUSE_RESUMES + 1)
        self.assertEqual(events[-1]["type"], "done")

    def test_search_is_only_switched_on_by_intent(self) -> None:
        for message, pending, expected in (
                ("What's my schedule this week?", None, False),
                ("How was my latest run?", None, False),
                ("What is the race date and course?", None, False),
                ("What is the race date and course?", {"event_name": "Marathon"}, True),
                ("Look up the official course map", None, True)):
            client = _Client(_text("Answer."))
            with patch.object(coach.db, "get_pending_event_profile", return_value=pending):
                self._events(client, message)
            self.assertEqual("tools" in client.requests[0], expected, message)

    def test_status_copy_has_no_dash(self) -> None:
        import re
        statuses = re.findall(r'"message": "([^"]+)"', inspect.getsource(coach.chat_events))
        self.assertIn("Connection hiccup. Retrying.", statuses)
        for status in statuses:
            self.assertNotIn("—", status)


class CachedPrefixTests(unittest.TestCase):
    def _history(self, count: int, size: int = 1000) -> list[dict]:
        return [{"id": i, "role": "user" if i % 2 else "assistant", "content": "x" * size,
                 "created_at": "2026-08-01T10:00:00"} for i in range(1, count + 1)]

    def test_a_short_history_is_sent_whole(self) -> None:
        history = self._history(30)
        self.assertEqual(coach._history_window(history), history)

    def test_a_long_history_starts_on_a_step_and_stays_there(self) -> None:
        starts = set()
        for count in range(300, 320):
            window = coach._history_window(self._history(count))
            starts.add(window[0]["id"])
            self.assertEqual(window[-1]["id"], count)
            self.assertLessEqual(sum(len(t["content"]) for t in window), coach._HISTORY_CHARS)
        self.assertEqual(len(starts), 1, starts)
        self.assertEqual(next(iter(starts)) % coach._HISTORY_STEP, 0)

    def test_turns_without_ids_fall_back_to_the_plain_window(self) -> None:
        history = [{"role": "user", "content": "x" * 1000} for _ in range(300)]
        window = coach._history_window(history)
        self.assertEqual(len(window), 80)

    def _prepared(self, history: list[dict], message: str = "how was my ride") -> list[dict]:
        with (patch.object(coach.db, "get_chat", return_value=history),
              patch.object(coach, "_context_block", return_value='{"live": 1}')):
            _today, messages = coach._prepare_chat(message)
        return messages

    def test_the_breakpoint_sits_on_the_last_stored_turn(self) -> None:
        history = [
            {"id": 1, "role": "assistant", "content": "Morning brief.", "created_at": "x"},
            {"id": 2, "role": "user", "content": "what is my swim", "created_at": "x"},
            {"id": 3, "role": "assistant", "content": "Easy 1500.", "created_at": "x"},
        ]
        messages = self._prepared(history)
        self.assertEqual(messages[0], {"role": "user", "content": "what is my swim"})
        self.assertEqual(messages[1], {"role": "assistant", "content": [{
            "type": "text", "text": "Easy 1500.", "cache_control": {"type": "ephemeral"}}]})
        final = messages[-1]
        self.assertEqual(final["role"], "user")
        self.assertEqual([block["type"] for block in final["content"]], ["text", "text"])
        self.assertEqual(final["content"][0]["text"], '<context>\n{"live": 1}\n</context>')
        self.assertEqual(final["content"][1], {"type": "text", "text": "how was my ride"})
        # The live context is never inside a cached block.
        self.assertTrue(all("cache_control" not in block for block in final["content"]))

    def test_the_stored_part_of_the_next_request_is_byte_identical(self) -> None:
        history = [{"id": 2, "role": "user", "content": "one", "created_at": "x"},
                   {"id": 3, "role": "assistant", "content": "two", "created_at": "x"}]
        first = self._prepared(history, "three")
        more = history + [{"id": 4, "role": "user", "content": "three", "created_at": "x"},
                          {"id": 5, "role": "assistant", "content": "four", "created_at": "x"}]
        second = self._prepared(more, "five")

        def plain(message: dict) -> tuple[str, str]:
            content = message["content"]
            return message["role"], content if isinstance(content, str) else content[0]["text"]
        self.assertEqual([plain(m) for m in second[:2]], [plain(m) for m in first[:2]])

    def test_an_empty_history_sends_only_the_live_turn(self) -> None:
        messages = self._prepared([])
        self.assertEqual(len(messages), 1)

    def test_the_request_has_no_automatic_breakpoint(self) -> None:
        with patch.object(coach.coaching_contract, "system_prompt", return_value=""):
            kwargs = coach._message_kwargs(200, [{"role": "user", "content": "hi"}])
        self.assertNotIn("cache_control", kwargs)
        self.assertEqual(kwargs["system"][0]["cache_control"], {"type": "ephemeral", "ttl": "1h"})
        self.assertEqual(kwargs["thinking"], {"type": "adaptive"})
        self.assertNotIn("container", kwargs)


class PromptPinTests(unittest.TestCase):
    def test_the_prompt_names_what_the_context_now_carries(self) -> None:
        prompt = coach._SYSTEM
        for needle in ("race.block_phase", "plan_adherence", "pattern.raise_now",
                       "PROTECT THE SWIM", "event_readiness", "goal_feasibility",
                       "SILENT defaults", f"reviewed {triathlon_knowledge.REVIEWED}"):
            self.assertIn(needle, prompt, needle)

    def test_the_prompt_keeps_its_standing_rules(self) -> None:
        prompt = coach._SYSTEM
        self.assertNotIn("never negotiable", prompt.lower())
        self.assertNotIn("—", prompt)
        self.assertNotIn("{{", prompt)
        self.assertIn("NAME IT ONCE", prompt)
        self.assertIn("specific sessions", prompt)

    def test_the_brief_instructions_only_raise_a_code_decided_pattern(self) -> None:
        for instruction in (coach._BRIEF_INSTRUCTION, coach._NIGHTLY_INSTRUCTION):
            self.assertIn("plan_adherence.pattern.raise_now", instruction)
            self.assertNotIn("—", instruction)

    def test_the_lifting_card_carries_no_rules_text(self) -> None:
        routine = {"title": "Upper A", "exercises": [
            {"exercise_template_id": "X1", "title": "Lat pulldown",
             "sets": [{"type": "normal", "reps": 8}]}]}
        view = coach._hevy_routine_view(routine, {"errors": [], "warnings": []})
        self.assertNotIn("rules", view or {})
        self.assertNotIn("shoulder", json.dumps(view or {}).lower())


class BriefTests(_DbCase):
    def _brief(self, *, evening: bool) -> dict:
        with (patch.object(coach.config, "ANTHROPIC_API_KEY", "sk-test"),
              patch.object(coach, "_context_block", return_value="{}"),
              patch.object(coach, "_is_evening", return_value=evening),
              patch.object(coach, "_stream_reply", return_value=_text("Good day. Swim tomorrow."))):
            return coach.morning_brief()

    def test_a_nightly_review_marks_itself_written(self) -> None:
        result = self._brief(evening=True)
        self.assertTrue(result["nightly"])
        self.assertEqual(db.get_meta(nudges.nightly_meta_key()), "2026-08-17")
        self.assertEqual(db.get_chat(limit=1)[-1]["content"], "Good day. Swim tomorrow.")

    def test_a_daytime_brief_does_not(self) -> None:
        result = self._brief(evening=False)
        self.assertFalse(result["nightly"])
        self.assertIsNone(db.get_meta(nudges.nightly_meta_key()))

    def test_a_context_that_cannot_be_built_is_an_error_not_a_crash(self) -> None:
        with (patch.object(coach.config, "ANTHROPIC_API_KEY", "sk-test"),
              patch.object(coach, "_context_block", side_effect=RuntimeError("garmin down"))):
            result = coach.morning_brief()
        self.assertEqual(result["source"], "context")
        self.assertIn("garmin down", result["error"])

    def test_nothing_writes_the_meta_row_nobody_reads(self) -> None:
        self.assertNotIn('set_meta("brief_sig"', inspect.getsource(coach))
        coach.accept_adjustment({"date": "2026-08-18", "title": "Easy run", "discipline": "run"})
        self.assertIsNone(db.get_meta("brief_sig"))


class ContextCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        coach.invalidate_context_cache()
        self.addCleanup(coach.invalidate_context_cache)

    @staticmethod
    def _safe(fn):
        return fn()

    def test_the_lock_is_free_while_the_reads_run(self) -> None:
        seen: dict[str, bool] = {}

        def read() -> str:
            free = coach._CONTEXT_LOCK.acquire(blocking=False)
            if free:
                coach._CONTEXT_LOCK.release()
            seen["free"] = free
            return "value"

        with patch.object(coach, "_live_calls", return_value={"readiness": read}):
            live = coach._live_context(self._safe)
        self.assertEqual(live, {"readiness": "value"})
        self.assertTrue(seen["free"])

    def test_a_fresh_section_is_reused_and_a_missing_one_is_fetched(self) -> None:
        calls = {"readiness": 0, "load": 0}

        def reader(name: str):
            def read() -> str:
                calls[name] += 1
                return f"{name}-{calls[name]}"
            return read

        with patch.object(coach, "_live_calls", return_value={"readiness": reader("readiness")}):
            coach._live_context(self._safe)
        both = {"readiness": reader("readiness"), "load": reader("load")}
        with patch.object(coach, "_live_calls", return_value=both):
            live = coach._live_context(self._safe)
        self.assertEqual(live, {"readiness": "readiness-1", "load": "load-1"})
        self.assertEqual(calls, {"readiness": 1, "load": 1})

    def test_priming_one_section_does_not_refresh_the_others(self) -> None:
        with patch.object(coach, "_live_calls", return_value={"load": lambda: "old"}):
            coach._live_context(self._safe)
        with coach._CONTEXT_LOCK:
            coach._CONTEXT_CACHE["times"]["load"] -= coach._CONTEXT_TTL_S + 1
        coach.prime_context_cache(readiness="primed")
        fetched = []
        calls = {"load": lambda: fetched.append("load") or "new",
                 "readiness": lambda: fetched.append("readiness") or "fetched"}
        with patch.object(coach, "_live_calls", return_value=calls):
            live = coach._live_context(self._safe)
        self.assertEqual(live, {"load": "new", "readiness": "primed"})
        self.assertEqual(fetched, ["load"])

    def test_a_build_that_was_invalidated_mid_flight_is_not_cached(self) -> None:
        def read() -> str:
            coach.invalidate_context_cache()
            return "stale"

        with patch.object(coach, "_live_calls", return_value={"load": read}):
            live = coach._live_context(self._safe)
        self.assertEqual(live, {"load": "stale"})
        self.assertFalse((coach._CONTEXT_CACHE.get("data") or {}).get("load"))


if __name__ == "__main__":
    unittest.main()
