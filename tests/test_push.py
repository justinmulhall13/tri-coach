"""Push delivery: a nudge is marked sent only after a device accepted it.

No network: the send itself is replaced, subscriptions live in a throwaway
database.
"""
from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import patch

from app import db, push

_DAY = "2026-08-20"


def _nudge(kind: str, title: str = "Title") -> dict:
    return {"id": kind, "kind": kind, "icon": "", "title": title, "detail": "Detail.",
            "priority": "med"}


class PushRunTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old_path, self._old_local = db._DB_PATH, db._local
        self._tmp = tempfile.TemporaryDirectory()
        db._DB_PATH = pathlib.Path(self._tmp.name) / "push.db"
        db._local = threading.local()
        self.nudges = [_nudge("unlogged", "Today's swim is not logged yet"),
                       _nudge("nightly", "Wrap up today with Coach Steve")]
        self.codes: list[int] = []
        self.sent: list[dict] = []
        for target in (
                patch.object(push.nudges, "get_nudges",
                             side_effect=lambda: {"date": _DAY, "nudges": list(self.nudges)}),
                patch.object(push, "configured", return_value=True),
                patch.object(push, "_send_one", side_effect=self._send)):
            target.start()
            self.addCleanup(target.stop)

    def tearDown(self) -> None:
        connection = getattr(db._local, "conn", None)
        if connection is not None:
            connection.close()
        db._DB_PATH, db._local = self._old_path, self._old_local
        self._tmp.cleanup()

    def _send(self, sub: dict, payload: dict) -> int:
        self.sent.append(payload)
        return self.codes.pop(0) if self.codes else 201

    @staticmethod
    def _subscribe(name: str = "phone") -> None:
        db.add_push_subscription(f"https://push.example.test/{name}",
                                 json.dumps({"endpoint": f"https://push.example.test/{name}"}))

    def test_a_failed_send_leaves_the_nudge_for_the_next_run(self) -> None:
        self._subscribe()
        self.codes = [0, 0]
        first = push.run()
        self.assertEqual((first["candidates"], first["sent"]), (2, 0))
        self.assertEqual(first["delivered"], [])
        self.assertEqual(first["pending"], ["unlogged", "nightly"])
        self.assertIsNone(db.get_meta(f"push_sent|{_DAY}|unlogged"))

        second = push.run()
        self.assertEqual(second["delivered"], ["unlogged", "nightly"])
        self.assertEqual(second["pending"], [])
        self.assertEqual(second["sent"], 2)
        self.assertEqual(db.get_meta(f"push_sent|{_DAY}|unlogged"), "1")

        third = push.run()
        self.assertEqual((third["candidates"], third["sent"]), (0, 0))

    def test_only_the_nudge_that_got_through_is_marked(self) -> None:
        self._subscribe()
        self.codes = [201, 500]
        result = push.run()
        self.assertEqual(result["delivered"], ["unlogged"])
        self.assertEqual(result["pending"], ["nightly"])
        self.assertEqual(db.get_meta(f"push_sent|{_DAY}|unlogged"), "1")
        self.assertIsNone(db.get_meta(f"push_sent|{_DAY}|nightly"))
        self.assertEqual(push.run()["titles"], ["Wrap up today with Coach Steve"])

    def test_one_device_accepting_is_enough(self) -> None:
        self._subscribe("phone")
        self._subscribe("laptop")
        self.nudges = [_nudge("unlogged")]
        self.codes = [0, 201]
        result = push.run()
        self.assertEqual(result["delivered"], ["unlogged"])
        self.assertEqual((result["sent"], result["subscriptions"]), (1, 2))

    def test_no_device_means_nothing_is_marked(self) -> None:
        result = push.run()
        self.assertEqual((result["sent"], result["subscriptions"]), (0, 0))
        self.assertEqual(result["pending"], ["unlogged", "nightly"])
        self.assertIsNone(db.get_meta(f"push_sent|{_DAY}|nightly"))

    def test_force_sends_again(self) -> None:
        self._subscribe()
        push.run()
        self.assertEqual(push.run()["candidates"], 0)
        self.assertEqual(push.run(force=True)["delivered"], ["unlogged", "nightly"])

    def test_a_dead_subscription_is_dropped(self) -> None:
        self._subscribe()
        self.codes = [410]
        result = push.run()
        self.assertEqual(result["subscriptions"], 0)
        self.assertEqual(result["delivered"], [])
        self.assertEqual(len(self.sent), 1)          # the rest are not sent to a dead device

    def test_a_corrupt_subscription_row_is_skipped(self) -> None:
        db.add_push_subscription("https://push.example.test/bad", "{not json")
        self._subscribe()
        self.assertEqual(push.run()["delivered"], ["unlogged", "nightly"])

    def test_the_payload_is_the_plain_title_and_detail(self) -> None:
        self._subscribe()
        push.run()
        self.assertEqual(self.sent[0], {"title": "Today's swim is not logged yet",
                                        "body": "Detail.", "tag": "unlogged",
                                        "icon": "/static/icon.png"})

    def test_unconfigured_push_delivers_nothing_and_marks_nothing(self) -> None:
        self._subscribe()
        with patch.object(push, "configured", return_value=False):
            result = push.run()
        self.assertEqual(result["sent"], 0)
        self.assertEqual(self.sent, [])
        self.assertIsNone(db.get_meta(f"push_sent|{_DAY}|unlogged"))

    def test_send_keeps_returning_the_total(self) -> None:
        self._subscribe()
        self.assertEqual(push.send(self.nudges), 2)
        self.assertEqual(push.send_each([]), {})


class SendOneTests(unittest.TestCase):
    def _module(self, behaviour) -> types.ModuleType:
        module = types.ModuleType("pywebpush")

        class WebPushException(Exception):
            def __init__(self, message: str, response=None) -> None:
                super().__init__(message)
                self.response = response

        module.WebPushException = WebPushException
        module.webpush = lambda **kwargs: behaviour(module, kwargs)
        return module

    def _send(self, behaviour) -> int:
        with patch.dict(sys.modules, {"pywebpush": self._module(behaviour)}), \
                patch.object(push, "_pem_path", return_value="/nonexistent.pem"):
            return push._send_one({"endpoint": "https://push.example.test/x"}, {"title": "t"})

    def test_a_network_error_is_a_failed_send_not_a_crash(self) -> None:
        def offline(_module, _kwargs):
            raise OSError("name resolution failed")
        self.assertEqual(self._send(offline), 0)

    def test_a_push_service_rejection_returns_its_status(self) -> None:
        def gone(module, _kwargs):
            raise module.WebPushException("gone", response=types.SimpleNamespace(status_code=410))
        self.assertEqual(self._send(gone), 410)

        def no_response(module, _kwargs):
            raise module.WebPushException("timeout")
        self.assertEqual(self._send(no_response), 0)

    def test_an_accepted_push_is_201(self) -> None:
        seen: dict = {}

        def accept(_module, kwargs):
            seen.update(kwargs)
        self.assertEqual(self._send(accept), 201)
        self.assertEqual(json.loads(seen["data"]), {"title": "t"})

    def test_a_missing_library_is_a_failed_send(self) -> None:
        with patch.dict(sys.modules, {"pywebpush": None}):
            self.assertEqual(push._send_one({"endpoint": "x"}, {"title": "t"}), 0)


if __name__ == "__main__":
    unittest.main()
