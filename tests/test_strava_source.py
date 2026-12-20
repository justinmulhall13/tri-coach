"""Strava as the backup activity source: Garmin wins, Strava fills the gaps.

No network: Strava's HTTP is replaced by a scripted function, and Garmin by a
stand-in client.
"""
from __future__ import annotations

import datetime
import json
import os
import pathlib
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import activity_detail, db, garmin_source, hevy_connector, main, strava_source


TODAY = datetime.date(2026, 12, 19)
NOW = datetime.datetime(2026, 12, 19, 18, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-8)))

# The athlete's real shapes from 2026-12-19, trimmed: a hike with no HR strap,
# and a ride with the HRM.
HIKE = {"id": 21404107645, "name": "Afternoon Hike", "sport_type": "Hike", "type": "Hike",
        "start_date_local": "2026-12-19T14:33:07Z", "distance": 8550.0, "moving_time": 6637,
        "elapsed_time": 7764, "total_elevation_gain": 218.8, "average_speed": 1.288,
        "has_heartrate": False, "trainer": False, "map": {"summary_polyline": "abc"}}
RIDE = {"id": 21402289232, "name": "Trying to keep up", "sport_type": "Ride", "type": "Ride",
        "start_date_local": "2026-12-19T11:21:38Z", "distance": 27628.2, "moving_time": 3967,
        "elapsed_time": 4058, "average_speed": 6.96, "has_heartrate": True,
        "average_heartrate": 141.2, "max_heartrate": 171.0, "device_watts": False,
        "average_watts": 160.0, "trainer": False}


def _garmin_row(activity_id, start, seconds, type_key="road_biking", **extra):
    return {"activityId": activity_id, "startTimeLocal": start, "activityType": {"typeKey": type_key},
            "duration": seconds, "elapsedDuration": seconds, "distance": 27600,
            "averageHR": 142, "maxHR": 170, "activityTrainingLoad": 80, "activityName": "Garmin ride",
            **extra}


class _Garmin:
    def __init__(self, rows=None, fail=False):
        self.rows = rows or []
        self.fail = fail

    def get_activities(self, start=0, limit=20):
        if self.fail:
            raise RuntimeError("garmin is down")
        return [dict(r) for r in self.rows[start:start + limit]]


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._old_path, self._old_local = db._DB_PATH, db._local
        self._tmp = tempfile.TemporaryDirectory()
        db._DB_PATH = pathlib.Path(self._tmp.name) / "strava.db"
        db._local = threading.local()
        self.addCleanup(self._restore_db)
        env = patch.dict(os.environ, {"STRAVA_CLIENT_ID": "123", "STRAVA_CLIENT_SECRET": "5eeded5ec7e7" * 3,
                                      "STRAVA_REFRESH_TOKEN": ""})
        env.start()
        self.addCleanup(env.stop)
        for name, value in (("local_today", TODAY), ("local_now", NOW)):
            p = patch.object(garmin_source.config, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        strava_source.reset_cache()
        strava_source._last.update({"error": "", "ok_at": None, "hold_until": 0.0})
        self.addCleanup(strava_source.reset_cache)
        saved = dict(garmin_source._LAST_ACTIVITIES)
        self.addCleanup(lambda: garmin_source._LAST_ACTIVITIES.update(saved))
        garmin_source._LAST_ACTIVITIES.update({"client": None, "rows": None, "fetched_at": None})
        self.calls: list[tuple] = []
        self.strava_rows = [HIKE, RIDE]
        self.strava_down = False

    def _restore_db(self) -> None:
        connection = getattr(db._local, "conn", None)
        if connection is not None:
            connection.close()
        db._DB_PATH, db._local = self._old_path, self._old_local
        self._tmp.cleanup()

    def _connect(self) -> None:
        db.set_meta(strava_source._META_REFRESH, "refresh-1")
        db.set_meta(strava_source._META_ACCESS, "access-1")
        db.set_meta(strava_source._META_EXPIRES, str(int(time.time()) + 3600))

    def _http(self, method, url, *, data=None, token=None):
        self.calls.append((method, url, data, token))
        if self.strava_down:
            raise strava_source.StravaError("Strava did not answer (URLError)")
        if url.endswith("/oauth/token"):
            return {"access_token": "access-2", "refresh_token": "refresh-2",
                    "expires_at": int(time.time()) + 21600,
                    "athlete": {"id": 9, "firstname": "J", "lastname": "M"}}
        if "/athlete/activities" in url:
            return [dict(r) for r in self.strava_rows] if "page=1" in url else []
        if "/streams" in url:
            return {"heartrate": {"data": [120, 130]}}
        if "/activities/" in url:
            return dict(RIDE, laps=[{"distance": 1000, "moving_time": 200, "average_speed": 5}])
        raise AssertionError(url)

    def _load(self, client, days=14):
        with patch.object(strava_source, "_http", self._http), \
                patch.object(garmin_source, "get_client", return_value=client), \
                patch.object(db, "get_manual_activities", return_value=[]):
            return garmin_source.get_recent_load(days)


class ShapeTests(_Base):
    def test_a_strava_row_reads_like_a_garmin_row(self) -> None:
        row = strava_source.to_garmin_shape(HIKE)
        self.assertEqual(row["activityId"], -21404107645)
        self.assertEqual(row["startTimeLocal"], "2026-12-19 14:33:07")
        self.assertEqual(row["activityType"]["typeKey"], "hiking")
        self.assertEqual(row["duration"], 6637)        # moving time, like Garmin's timer time
        self.assertEqual(row["elapsedDuration"], 7764)
        self.assertNotIn("averageHR", row)              # no strap, no heart rate
        self.assertIsNone(row["activityTrainingLoad"])  # Strava has no Garmin load
        self.assertEqual(strava_source.provider(row), "Strava")

    def test_heart_rate_is_kept_and_estimated_watts_are_not(self) -> None:
        row = strava_source.to_garmin_shape(RIDE)
        self.assertEqual(row["averageHR"], 141.2)
        self.assertEqual(row["activityType"]["typeKey"], "road_biking")
        self.assertNotIn("avgPower", row)
        metered = strava_source.to_garmin_shape(dict(RIDE, device_watts=True))
        self.assertEqual(metered["avgPower"], 160.0)
        self.assertEqual(garmin_source._bucket("road_biking"), "bike")

    def test_bad_rows_are_skipped(self) -> None:
        self.assertIsNone(strava_source.to_garmin_shape({"id": "x"}))
        self.assertIsNone(strava_source.to_garmin_shape({"id": 1, "start_date_local": ""}))
        self.assertIsNone(strava_source.to_garmin_shape(None))


class MergeTests(_Base):
    def test_garmin_wins_the_same_session(self) -> None:
        garmin = [_garmin_row(5, "2026-12-19 11:21:40", 4000)]
        strava = [strava_source.to_garmin_shape(RIDE), strava_source.to_garmin_shape(HIKE)]
        merged = strava_source.merge(garmin, strava)
        self.assertEqual([r["activityId"] for r in merged], [-21404107645, 5])

    def test_a_late_garmin_start_still_matches_by_overlap(self) -> None:
        garmin = [_garmin_row(5, "2026-12-19 11:30:00", 3500)]
        self.assertTrue(strava_source.is_duplicate(strava_source.to_garmin_shape(RIDE), garmin[0]))

    def test_a_run_straight_after_a_ride_is_its_own_session(self) -> None:
        ride = _garmin_row(5, "2026-12-19 09:00:00", 3600)
        run = strava_source.to_garmin_shape(dict(HIKE, sport_type="Run",
                                                 start_date_local="2026-12-19T10:02:00Z",
                                                 moving_time=1800, elapsed_time=1800))
        self.assertFalse(strava_source.is_duplicate(run, ride))

    def test_old_strava_rows_are_not_padded_onto_a_full_page(self) -> None:
        merged = strava_source.merge([_garmin_row(5, "2026-12-19 06:00:00", 600)],
                                     [strava_source.to_garmin_shape(dict(HIKE, start_date_local="2026-11-01T10:00:00Z"))],
                                     not_before="2026-12-01")
        self.assertEqual(len(merged), 1)


class RecentLoadTests(_Base):
    def test_off_until_connected(self) -> None:
        load = self._load(_Garmin([_garmin_row(5, "2026-12-18 08:00:00", 3600)]))
        self.assertEqual(load["providers"], ["Garmin"])
        self.assertEqual(self.calls, [])

    def test_strava_only_sessions_join_and_duplicates_do_not(self) -> None:
        self._connect()
        garmin = _Garmin([_garmin_row(5, "2026-12-19 11:21:38", 4058),
                          _garmin_row(4, "2026-12-17 08:00:00", 3600)])
        load = self._load(garmin)
        by_id = {a["activity_id"]: a for a in load["activities"]}
        self.assertEqual(set(by_id), {5, 4, -21404107645})
        self.assertEqual(by_id[5]["provider"], "Garmin")
        self.assertEqual(by_id[-21404107645]["provider"], "Strava")
        self.assertIsNone(by_id[-21404107645]["load"])
        self.assertEqual(load["providers"], ["Garmin", "Strava"])
        # The Garmin freshness marker never points at a Strava row.
        self.assertEqual(load["latest_garmin_activity"]["activity_id"], 5)

    def test_garmin_down_with_nothing_held_falls_back_to_strava(self) -> None:
        self._connect()
        load = self._load(_Garmin(fail=True))
        self.assertIn("activities are from Strava", load["garmin_unavailable"])
        self.assertEqual({a["provider"] for a in load["activities"]}, {"Strava"})
        self.assertEqual(len(load["activities"]), 2)

    def test_garmin_down_and_strava_down_still_raises(self) -> None:
        self._connect()
        self.strava_down = True
        with self.assertRaises(garmin_source.GarminReadError):
            self._load(_Garmin(fail=True))

    def test_strava_down_never_fails_a_garmin_read(self) -> None:
        self._connect()
        self.strava_down = True
        load = self._load(_Garmin([_garmin_row(5, "2026-12-18 08:00:00", 3600)]))
        self.assertEqual([a["activity_id"] for a in load["activities"]], [5])
        self.assertIn("did not answer", strava_source.status()["last_error"])

    def test_strava_is_read_once_inside_the_window(self) -> None:
        self._connect()
        garmin = _Garmin([_garmin_row(5, "2026-12-18 08:00:00", 3600)])
        self._load(garmin)
        self._load(garmin, days=7)
        lists = [c for c in self.calls if "/athlete/activities" in c[1]]
        self.assertEqual(len(lists), 1)


class HistoryTests(_Base):
    def test_deep_history_merges_strava_and_survives_garmin_down(self) -> None:
        self._connect()
        with patch.object(strava_source, "_http", self._http), \
                patch.object(garmin_source, "get_client",
                             return_value=_Garmin([_garmin_row(5, "2026-12-19 11:21:38", 4058)])):
            answer = garmin_source.activity_history(120)
        self.assertEqual([a["activityId"] for a in answer["activities"]], [-21404107645, 5])
        with patch.object(strava_source, "_http", self._http), \
                patch.object(garmin_source, "get_client", return_value=_Garmin(fail=True)):
            down = garmin_source.activity_history(30)
        self.assertTrue(down["garmin_unavailable"])
        self.assertEqual(len(down["activities"]), 2)


class TokenTests(_Base):
    def test_an_expired_token_is_refreshed_and_the_new_refresh_token_kept(self) -> None:
        self._connect()
        db.set_meta(strava_source._META_EXPIRES, "0")
        with patch.object(strava_source, "_http", self._http):
            self.assertEqual(strava_source._access_token(), "access-2")
        self.assertEqual(db.get_meta(strava_source._META_REFRESH), "refresh-2")
        sent = self.calls[0][2]
        self.assertEqual(sent["refresh_token"], "refresh-1")

    def test_connect_needs_the_state_this_app_minted(self) -> None:
        url = strava_source.authorize_url("https://example.test/strava/callback")
        self.assertIn("activity%3Aread_all", url)
        state = json.loads(db.get_meta(strava_source._META_STATE))["state"]
        with patch.object(strava_source, "_http", self._http):
            with self.assertRaises(strava_source.StravaError):
                strava_source.complete_connect("code", "forged", "read,activity:read_all")
            done = strava_source.complete_connect("code", state, "read,activity:read_all")
            self.assertTrue(done["connected"])
            # One use only.
            with self.assertRaises(strava_source.StravaError):
                strava_source.complete_connect("code", state, "read,activity:read_all")

    def test_status_never_carries_a_secret(self) -> None:
        self._connect()
        text = json.dumps(strava_source.status())
        for secret in ("5eeded5ec7e7" * 3, "refresh-1", "access-1"):
            self.assertNotIn(secret, text)


class PastedKeysTests(_Base):
    def test_placeholders_left_in_the_command_are_ignored(self) -> None:
        with patch.dict(os.environ, {"STRAVA_CLIENT_ID": "yourID", "STRAVA_CLIENT_SECRET": "yourSecret"}):
            self.assertFalse(strava_source.configured())
            self.assertEqual(strava_source._client_id(), "")

    def test_pasted_keys_win_and_are_never_shown_back(self) -> None:
        secret = "a" * 40
        with patch.dict(os.environ, {"STRAVA_CLIENT_ID": "yourID", "STRAVA_CLIENT_SECRET": "yourSecret"}):
            state = strava_source.save_app_credentials(" 123456 ", secret.upper())
            self.assertTrue(state["configured"])
            self.assertEqual(state["credentials_from"], "settings")
            self.assertEqual(state["client_id"], "123456")
            self.assertNotIn(secret, json.dumps(state))
            self.assertEqual(strava_source._client_secret(), secret)

    def test_bad_shapes_are_refused_with_a_hint(self) -> None:
        with self.assertRaises(strava_source.StravaError):
            strava_source.save_app_credentials("yourID", "a" * 40)
        with self.assertRaises(strava_source.StravaError):
            strava_source.save_app_credentials("123456", "yourSecret")

    def test_new_keys_drop_the_old_apps_token(self) -> None:
        self._connect()
        strava_source.save_app_credentials("654321", "b" * 40)
        self.assertFalse(strava_source.enabled())


class RouteTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        previous = hevy_connector.connector()
        hevy_connector.reset()
        self.addCleanup(hevy_connector.configure, previous)
        self.client = TestClient(main.app)

    def test_callback_is_open_but_connect_is_behind_the_token(self) -> None:
        with patch.object(main.config, "ACCESS_TOKEN", "s3cret"):
            self.assertEqual(self.client.post("/api/integrations/strava/connect").status_code, 401)
            ok = self.client.post("/api/integrations/strava/connect",
                                  headers={"X-Access-Token": "s3cret", "host": "tri.test",
                                           "x-forwarded-proto": "https"})
            self.assertEqual(ok.status_code, 200)
            self.assertIn("redirect_uri=https%3A%2F%2Ftri.test%2Fstrava%2Fcallback", ok.json()["url"])
            page = self.client.get("/strava/callback?code=x&state=forged")
            self.assertEqual(page.status_code, 200)
            self.assertIn("expired", page.text)

    def test_keys_route_is_behind_the_token_and_validates(self) -> None:
        with patch.object(main.config, "ACCESS_TOKEN", "s3cret"):
            body = {"client_id": "123456", "client_secret": "c" * 40}
            self.assertEqual(self.client.post("/api/integrations/strava/app", json=body).status_code, 401)
            bad = self.client.post("/api/integrations/strava/app", headers={"X-Access-Token": "s3cret"},
                                   json={"client_id": "yourID", "client_secret": "x"})
            self.assertEqual(bad.status_code, 400)
            ok = self.client.post("/api/integrations/strava/app", headers={"X-Access-Token": "s3cret"},
                                  json=body)
            self.assertEqual(ok.status_code, 200)
            self.assertNotIn("c" * 40, ok.text)

    def test_health_lists_strava(self) -> None:
        with patch.object(main.garmin_source, "read_cache_stats", return_value={}):
            body = self.client.get("/api/health").json()
        self.assertIn("strava", body["sources"])
        self.assertNotIn("5eeded5ec7e7" * 3, json.dumps(body))


class PageTests(unittest.TestCase):
    def test_connect_never_navigates_the_app_away(self) -> None:
        page = (pathlib.Path(__file__).resolve().parent.parent / "static" / "index.html").read_text()
        start = page.index('$("strava-connect").onclick')
        handler = page[start:page.index("};", start)]
        # The Mac app's window cannot show Strava's sign-in and goes blank.
        self.assertNotIn("location.href", handler)
        self.assertNotIn("location.assign", handler)
        self.assertIn('$("strava-url").value=r.url', handler)


class DetailTests(_Base):
    def test_a_negative_id_opens_the_strava_activity(self) -> None:
        self._connect()
        with patch.object(strava_source, "_http", self._http):
            detail = activity_detail.get_detail(-21402289232)
        self.assertEqual(detail["provider"], "Strava")
        self.assertEqual(detail["stats"]["hr_avg"], 141)
        self.assertIsNone(detail["stats"]["avg_power_w"])   # estimated watts stay out
        self.assertEqual(detail["splits"][0]["km"], 1.0)
        self.assertEqual(detail["series"]["hr"], [120, 130])


if __name__ == "__main__":
    unittest.main()
