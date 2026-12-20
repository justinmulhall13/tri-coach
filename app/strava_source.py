"""Strava as the backup activity source.

Garmin is the source of truth. Strava fills the gaps: a session that only exists
on Strava (recorded on the phone while the watch is away, or while Garmin is not
answering) is added to the activity list, and a session Garmin also has is
dropped from the Strava side. Garmin always wins a duplicate.

Strava rows are reshaped into Garmin's activity-list dict (``startTimeLocal``,
``activityType.typeKey``, ``duration`` ...) so every reader downstream of
``garmin_source`` handles them with no special case. Each carries
``_tc_provider: "Strava"`` and a NEGATIVE ``activityId`` (minus the Strava id),
which keeps ids integers, keeps them from ever colliding with a Garmin id, and
lets ``activity_detail`` route the detail sheet to Strava.

Nothing is invented. Strava has no Garmin training load, so ``load`` stays
None. Power is only carried when it came from a power meter
(``device_watts``); Strava's estimated watts are not measurements.

Off until ``STRAVA_CLIENT_ID`` and ``STRAVA_CLIENT_SECRET`` are set and the
athlete has connected once (Settings > Connect Strava), or a
``STRAVA_REFRESH_TOKEN`` is supplied. Read-only: this module never writes to
Strava. Tokens and secrets never appear in an error message or in ``status()``.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import secrets
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

_OAUTH_AUTHORIZE = "https://www.strava.com/oauth/authorize"
_OAUTH_TOKEN = "https://www.strava.com/oauth/token"
_DEFAULT_API_BASE = "https://www.strava.com/api/v3"
_SCOPE = "read,activity:read_all"
_TIMEOUT_S = 15
_PAGE = 100
_MAX_PAGES = 15

# The recent window is re-read every few minutes (one request, usually); older
# rows only change when an activity is edited, so they are held for hours.
_RECENT_DAYS = 70
_RECENT_TTL_S = 5 * 60
_OLDER_TTL_S = 6 * 60 * 60
# After a failure, hold off so a slow Strava never stalls every page load.
_FAILURE_HOLD_S = 60
_STATE_TTL_S = 15 * 60

_META_REFRESH = "strava_refresh_token"
_META_ACCESS = "strava_access_token"
_META_EXPIRES = "strava_access_expires_at"
_META_ATHLETE = "strava_athlete"
_META_STATE = "strava_oauth_state"

_lock = threading.Lock()
_token_lock = threading.Lock()
_cache: dict[str, Any] = {
    "recent": None, "recent_mono": 0.0, "recent_wall": 0.0,
    "older": None, "older_reach": None, "older_mono": 0.0, "older_wall": 0.0,
}
_last: dict[str, Any] = {"error": "", "ok_at": None, "hold_until": 0.0}


class StravaError(RuntimeError):
    """A Strava failure. The message never carries a token or the client secret."""


# --- configuration -------------------------------------------------------------

def _env(key: str) -> str:
    return (os.environ.get(key) or "").strip()


_META_CLIENT_ID = "strava_client_id"
_META_CLIENT_SECRET = "strava_client_secret"
_ID_RE = re.compile(r"^\d{3,12}$")
_SECRET_RE = re.compile(r"^[0-9a-f]{20,80}$")


def _valid_id(value: str) -> bool:
    return bool(_ID_RE.match(value or ""))


def _valid_secret(value: str) -> bool:
    return bool(_SECRET_RE.match(value or ""))


def _client_id() -> str:
    # Pasted in Settings wins over the environment, and a value that cannot be
    # a Strava client id (a placeholder left in a command) is ignored.
    for value in ((_meta(_META_CLIENT_ID) or "").strip(), _env("STRAVA_CLIENT_ID")):
        if _valid_id(value):
            return value
    return ""


def _client_secret() -> str:
    for value in ((_meta(_META_CLIENT_SECRET) or "").strip(), _env("STRAVA_CLIENT_SECRET")):
        if _valid_secret(value):
            return value
    return ""


def _credential_source() -> str | None:
    if _valid_id((_meta(_META_CLIENT_ID) or "").strip()):
        return "settings"
    if _valid_id(_env("STRAVA_CLIENT_ID")):
        return "environment"
    return None


def save_app_credentials(client_id: Any, client_secret: Any) -> dict[str, Any]:
    """Store the Strava app's id and secret pasted in Settings.

    Both are checked for shape first. Changing the app drops any athlete token
    from the previous one, since Strava ties tokens to the app that issued them.
    """
    cid = re.sub(r"\s+", "", str(client_id or ""))
    secret = re.sub(r"\s+", "", str(client_secret or "")).lower()
    if not _valid_id(cid):
        raise StravaError("The Client ID is the number on your Strava API page, usually 5 or 6 digits.")
    if not _valid_secret(secret):
        raise StravaError("The Client Secret is the long letters-and-numbers code on your Strava API "
                          "page. Tap show next to it, then copy it.")
    if cid != _client_id() or secret != _client_secret():
        for key in (_META_REFRESH, _META_ACCESS, _META_EXPIRES, _META_ATHLETE):
            _set_meta(key, "")
    _set_meta(_META_CLIENT_ID, cid)
    _set_meta(_META_CLIENT_SECRET, secret)
    reset_cache()
    return status()


def _api_base() -> str:
    return (_env("STRAVA_API_BASE") or _DEFAULT_API_BASE).rstrip("/")


def _meta(key: str) -> str | None:
    try:
        from . import db
        return db.get_meta(key)
    except Exception:  # noqa: BLE001 - no database means not connected
        return None


def _set_meta(key: str, value: str) -> None:
    from . import db
    db.set_meta(key, value)


def _refresh_token() -> str:
    # The stored token wins: Strava rotates refresh tokens, so the one saved
    # after the last refresh is newer than anything set in the environment.
    return (_meta(_META_REFRESH) or "").strip() or _env("STRAVA_REFRESH_TOKEN")


def configured() -> bool:
    """The app credentials are set (connecting is possible)."""
    return bool(_client_id() and _client_secret())


def enabled() -> bool:
    """Strava can be read: app credentials plus an athlete token."""
    return configured() and bool(_refresh_token())


def status() -> dict[str, Any]:
    athlete = None
    raw = _meta(_META_ATHLETE)
    if raw:
        try:
            athlete = json.loads(raw)
        except ValueError:
            athlete = None
    return {
        "provider": "strava",
        "role": "backup activity source; Garmin wins every duplicate",
        "configured": configured(),
        "connected": enabled(),
        "credentials_from": _credential_source(),
        "client_id": _client_id() or None,
        "athlete": athlete,
        "last_ok": _last["ok_at"],
        "last_error": _last["error"] or None,
    }


# --- HTTP ----------------------------------------------------------------------

def _http(method: str, url: str, *, data: dict[str, Any] | None = None,
          token: str | None = None) -> Any:
    body = urlencode(data).encode() if data is not None else None
    headers = {"Accept": "application/json", "User-Agent": "Tri-Coach/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = Request(url, data=body, method=method, headers=headers)
    try:
        with urlopen(req, timeout=_TIMEOUT_S) as resp:  # noqa: S310 - fixed https hosts
            raw = resp.read()
    except HTTPError as exc:
        raise StravaError(f"Strava answered HTTP {exc.code}") from None
    except (URLError, TimeoutError, OSError) as exc:
        raise StravaError(f"Strava did not answer ({type(exc).__name__})") from None
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise StravaError("Strava returned invalid JSON") from None


def _save_tokens(answer: dict[str, Any]) -> str:
    access = answer.get("access_token")
    if not isinstance(access, str) or not access:
        raise StravaError("Strava token answer had no access token")
    refresh = answer.get("refresh_token")
    if isinstance(refresh, str) and refresh:
        _set_meta(_META_REFRESH, refresh)
    expires = answer.get("expires_at")
    _set_meta(_META_ACCESS, access)
    _set_meta(_META_EXPIRES, str(int(expires)) if isinstance(expires, (int, float)) else "0")
    athlete = answer.get("athlete")
    if isinstance(athlete, dict) and athlete.get("id"):
        _set_meta(_META_ATHLETE, json.dumps({
            "id": athlete.get("id"),
            "name": " ".join(str(athlete.get(k) or "") for k in ("firstname", "lastname")).strip() or None,
        }))
    return access


def _access_token() -> str:
    """A live access token, refreshed inside its last five minutes."""
    if not enabled():
        raise StravaError("Strava is not connected")
    with _token_lock:
        access = _meta(_META_ACCESS)
        try:
            expires = int(_meta(_META_EXPIRES) or 0)
        except ValueError:
            expires = 0
        if access and expires - time.time() > 300:
            return access
        answer = _http("POST", _OAUTH_TOKEN, data={
            "client_id": _client_id(), "client_secret": _client_secret(),
            "grant_type": "refresh_token", "refresh_token": _refresh_token(),
        })
        if not isinstance(answer, dict):
            raise StravaError("Strava token answer was not an object")
        return _save_tokens(answer)


# --- OAuth connect ----------------------------------------------------------------

def authorize_url(redirect_uri: str) -> str:
    """The Strava consent page; mints a one-time state the callback must return."""
    if not configured():
        raise StravaError("Set STRAVA_CLIENT_ID and STRAVA_CLIENT_SECRET first")
    state = secrets.token_urlsafe(24)
    _set_meta(_META_STATE, json.dumps({"state": state, "exp": time.time() + _STATE_TTL_S}))
    return f"{_OAUTH_AUTHORIZE}?" + urlencode({
        "client_id": _client_id(), "redirect_uri": redirect_uri,
        "response_type": "code", "approval_prompt": "auto", "scope": _SCOPE,
        "state": state,
    })


def complete_connect(code: str, state: str, scope: str = "") -> dict[str, Any]:
    """Exchange the code from Strava's redirect. The state must match and be fresh."""
    raw = _meta(_META_STATE)
    try:
        held = json.loads(raw) if raw else {}
    except ValueError:
        held = {}
    if not (state and isinstance(held, dict) and held.get("state")
            and secrets.compare_digest(str(held["state"]), state)
            and float(held.get("exp") or 0) > time.time()):
        raise StravaError("This Strava link has expired. Start again from Settings.")
    _set_meta(_META_STATE, "")
    if scope and "activity:read" not in scope:
        raise StravaError("Strava did not grant activity access. Tick the activity box and try again.")
    answer = _http("POST", _OAUTH_TOKEN, data={
        "client_id": _client_id(), "client_secret": _client_secret(),
        "code": code, "grant_type": "authorization_code",
    })
    if not isinstance(answer, dict):
        raise StravaError("Strava token answer was not an object")
    _save_tokens(answer)
    reset_cache()
    return status()


# --- reading ------------------------------------------------------------------

def reset_cache(*, recent_only: bool = False) -> None:
    """Forget held Strava rows. A refresh drops only the recent window."""
    with _lock:
        _cache.update({"recent": None, "recent_mono": 0.0, "recent_wall": 0.0})
        if not recent_only:
            _cache.update({"older": None, "older_reach": None, "older_mono": 0.0,
                           "older_wall": 0.0})
            _last["hold_until"] = 0.0


def _fresh(mono: float, wall: float, ttl: float) -> bool:
    return 0 <= time.monotonic() - mono < ttl and 0 <= time.time() - wall < ttl


def _epoch(day: datetime.date) -> int:
    from . import config
    start = datetime.datetime.combine(day, datetime.time(0, 0), tzinfo=config.local_tz())
    return int(start.timestamp())


def _list_between(after: datetime.date, before: datetime.date | None) -> list[dict[str, Any]]:
    token = _access_token()
    rows: list[dict[str, Any]] = []
    params: dict[str, Any] = {"after": _epoch(after), "per_page": _PAGE}
    if before is not None:
        params["before"] = _epoch(before)
    for page in range(1, _MAX_PAGES + 1):
        params["page"] = page
        got = _http("GET", f"{_api_base()}/athlete/activities?{urlencode(params)}", token=token)
        if not isinstance(got, list):
            raise StravaError("Strava returned no activity list")
        rows.extend(r for r in got if isinstance(r, dict))
        if len(got) < _PAGE:
            break
    return rows


def raw_activities(days: int) -> list[dict[str, Any]]:
    """Strava activities for the last ``days`` days, in Garmin's list shape, newest first.

    Returns [] when Strava is not connected or does not answer: Strava is the
    backup, so its failure never fails a Garmin read. The failure is recorded
    for ``status()``.
    """
    if not enabled():
        return []
    from . import config
    today = config.local_today()
    cutoff = today - datetime.timedelta(days=max(1, int(days)))
    split = today - datetime.timedelta(days=_RECENT_DAYS)
    with _lock:
        if time.monotonic() < _last["hold_until"]:
            recent = _cache["recent"] or []
            older = _cache["older"] if cutoff < split else []
            return _shape_all([*recent, *(older or [])], cutoff)
        try:
            if _cache["recent"] is None or not _fresh(_cache["recent_mono"], _cache["recent_wall"], _RECENT_TTL_S):
                _cache["recent"] = _list_between(split, None)
                _cache["recent_mono"], _cache["recent_wall"] = time.monotonic(), time.time()
            older: list[dict[str, Any]] = []
            if cutoff < split:
                reach = _cache["older_reach"]
                if (_cache["older"] is None or reach is None or reach > cutoff
                        or not _fresh(_cache["older_mono"], _cache["older_wall"], _OLDER_TTL_S)):
                    _cache["older"] = _list_between(cutoff, split)
                    _cache["older_reach"] = cutoff
                    _cache["older_mono"], _cache["older_wall"] = time.monotonic(), time.time()
                older = _cache["older"] or []
            _last.update({"error": "", "ok_at": datetime.datetime.now(datetime.timezone.utc)
                          .isoformat(timespec="seconds")})
        except StravaError as exc:
            _last.update({"error": str(exc), "hold_until": time.monotonic() + _FAILURE_HOLD_S})
            older = (_cache["older"] or []) if cutoff < split else []
        return _shape_all([*(_cache["recent"] or []), *older], cutoff)


def _shape_all(rows: list[dict[str, Any]], cutoff: datetime.date) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[Any] = set()
    for row in rows:
        shaped = to_garmin_shape(row)
        if shaped is None or shaped["activityId"] in seen:
            continue
        if shaped["startTimeLocal"][:10] < cutoff.isoformat():
            continue
        seen.add(shaped["activityId"])
        out.append(shaped)
    out.sort(key=lambda a: a["startTimeLocal"], reverse=True)
    return out


# Strava sport_type -> a Garmin typeKey that ``garmin_source._bucket`` sorts the
# same way Garmin's own would. Unknown sports keep a lower-cased name, which
# buckets as "other" (or "mobility" for yoga and the like).
_TYPE_KEY = {
    "Run": "running", "TrailRun": "trail_running", "VirtualRun": "treadmill_running",
    "Ride": "road_biking", "GravelRide": "gravel_cycling", "MountainBikeRide": "mountain_biking",
    "VirtualRide": "virtual_ride", "EBikeRide": "e_bike_fitness", "EMountainBikeRide": "e_bike_mountain",
    "Velomobile": "cycling", "Handcycle": "cycling",
    "Swim": "lap_swimming",
    "WeightTraining": "strength_training", "Crossfit": "strength_training",
    "Hike": "hiking", "Walk": "walking", "Yoga": "yoga", "Pilates": "pilates",
    "Rowing": "rowing", "VirtualRow": "indoor_rowing", "Elliptical": "elliptical",
    "StairStepper": "stair_climbing", "Workout": "other", "HighIntensityIntervalTraining": "hiit",
    "AlpineSki": "resort_skiing", "BackcountrySki": "backcountry_skiing",
    "NordicSki": "cross_country_skiing", "Snowboard": "resort_snowboarding",
    "Snowshoe": "snow_shoe", "RockClimbing": "rock_climbing",
}


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None


def to_garmin_shape(act: Any) -> dict[str, Any] | None:
    """One Strava activity summary as a Garmin activity-list dict, or None."""
    if not isinstance(act, dict):
        return None
    sid = act.get("id")
    try:
        sid = int(sid)
    except (TypeError, ValueError):
        return None
    start = str(act.get("start_date_local") or "")
    if len(start) < 19:
        return None
    sport = str(act.get("sport_type") or act.get("type") or "")
    if sport == "Swim" and act.get("trainer") is False and (act.get("map") or {}).get("summary_polyline"):
        type_key = "open_water_swimming"
    else:
        type_key = _TYPE_KEY.get(sport, sport.lower() or "other")
    moving = _num(act.get("moving_time"))
    elapsed = _num(act.get("elapsed_time"))
    row: dict[str, Any] = {
        "activityId": -sid,
        "activityName": act.get("name") or sport or "Activity",
        # Strava writes local time with a Z it does not mean; Garmin uses a space.
        "startTimeLocal": start[:19].replace("T", " "),
        "activityType": {"typeKey": type_key},
        # Garmin's ``duration`` is timer time, which is what Strava calls moving time.
        "duration": moving or elapsed or 0.0,
        "elapsedDuration": elapsed or moving or 0.0,
        "movingDuration": moving,
        "distance": _num(act.get("distance")),
        "averageSpeed": _num(act.get("average_speed")),
        "elevationGain": act.get("total_elevation_gain"),
        "activityTrainingLoad": None,
        "_tc_provider": "Strava",
        "_tc_strava_id": sid,
    }
    if act.get("has_heartrate"):
        if _num(act.get("average_heartrate")):
            row["averageHR"] = act["average_heartrate"]
        if _num(act.get("max_heartrate")):
            row["maxHR"] = act["max_heartrate"]
    if act.get("device_watts"):
        if _num(act.get("average_watts")):
            row["avgPower"] = act["average_watts"]
        if _num(act.get("weighted_average_watts")):
            row["normPower"] = act["weighted_average_watts"]
    return row


# --- merging ---------------------------------------------------------------------

def _span(row: dict[str, Any]) -> tuple[datetime.datetime, datetime.datetime] | None:
    start = str(row.get("startTimeLocal") or "")
    try:
        begin = datetime.datetime.fromisoformat(start[:19].replace("T", " "))
    except ValueError:
        return None
    seconds = row.get("elapsedDuration") or row.get("duration") or 0
    if not isinstance(seconds, (int, float)) or seconds <= 0:
        seconds = 60
    return begin, begin + datetime.timedelta(seconds=float(seconds))


def is_duplicate(strava_row: dict[str, Any], garmin_row: dict[str, Any]) -> bool:
    """The same session recorded (or synced) on both sides.

    The two time spans overlap for at least half of the shorter one, or they
    start within two minutes of each other. Sport is not compared: Garmin and
    Strava name the same hike or ride differently, and one person does not do
    two sessions at once. A run started straight after a ride (a brick) overlaps
    it by nothing and stays its own session.
    """
    a, b = _span(strava_row), _span(garmin_row)
    if a is None or b is None:
        return False
    if abs((a[0] - b[0]).total_seconds()) <= 120:
        return True
    overlap = (min(a[1], b[1]) - max(a[0], b[0])).total_seconds()
    shorter = min((a[1] - a[0]).total_seconds(), (b[1] - b[0]).total_seconds())
    return overlap > 0 and shorter > 0 and overlap >= 0.5 * shorter


def merge(garmin_rows: list[Any], strava_rows: list[dict[str, Any]],
          *, not_before: str | None = None) -> list[Any]:
    """Garmin rows plus the Strava rows Garmin does not already have, newest first.

    ``not_before`` (an ISO date) drops Strava rows older than the oldest day the
    Garmin rows cover, so a page that stops at 100 activities is not padded
    with old Strava-only history it cannot vouch for.
    """
    garmin = [g for g in garmin_rows if isinstance(g, dict)]
    extra = []
    for row in strava_rows:
        if not_before and str(row.get("startTimeLocal") or "")[:10] < not_before:
            continue
        if any(is_duplicate(row, g) for g in garmin):
            continue
        extra.append(row)
    if not extra:
        return list(garmin_rows)
    merged = [*garmin_rows, *extra]
    merged.sort(key=lambda a: str(a.get("startTimeLocal") or "") if isinstance(a, dict) else "",
                reverse=True)
    return merged


def provider(raw: Any) -> str:
    return "Strava" if isinstance(raw, dict) and raw.get("_tc_provider") == "Strava" else "Garmin"


# --- one activity ------------------------------------------------------------------

def _decode_polyline(text: str) -> list[list[float]]:
    points: list[list[float]] = []
    index = lat = lng = 0
    while index < len(text):
        for coord in range(2):
            shift = result = 0
            while True:
                if index >= len(text):
                    return points
                byte = ord(text[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if coord == 0:
                lat += delta
            else:
                lng += delta
        points.append([lat / 1e5, lng / 1e5])
    return points


def activity(strava_id: int) -> dict[str, Any]:
    """The detailed Strava activity (summary, laps, map)."""
    token = _access_token()
    got = _http("GET", f"{_api_base()}/activities/{int(strava_id)}", token=token)
    if not isinstance(got, dict):
        raise StravaError("Strava returned no activity")
    return got


def streams(strava_id: int) -> dict[str, list]:
    token = _access_token()
    keys = "time,distance,heartrate,velocity_smooth,watts,altitude"
    got = _http("GET", f"{_api_base()}/activities/{int(strava_id)}/streams?"
                + urlencode({"keys": keys, "key_by_type": "true"}), token=token)
    if not isinstance(got, dict):
        return {}
    return {k: v.get("data") for k, v in got.items()
            if isinstance(v, dict) and isinstance(v.get("data"), list)}


def route(detail: dict[str, Any]) -> list[list[float]]:
    line = ((detail.get("map") or {}).get("polyline")
            or (detail.get("map") or {}).get("summary_polyline") or "")
    return _decode_polyline(line) if isinstance(line, str) and line else []
