"""Direct Garmin pull layer.

Reads go through `get_client()`: Garmin's official Personal API where it has the
data and a key is set, the public `garminconnect` library for everything else.

Measured values returned here come from the Garmin API. When a metric is
unavailable we return None and record it in a `missing` list; a missing
measurement is never filled in. Resting-HR, VO2 and HR-zone reads are resolved
defensively against the fields Garmin actually returns.

Two parts of the fitness-age record are worked out by the app (`fitness_age`)
from a printed table instead of read from Garmin, and each says so itself:
- `estimate` (source "estimated", no provider): a fitness age from VO2max,
  present only when Garmin has no fitness age of its own;
- the VO2max `rating`, `rank`, `group` and `bands` (rating_source "derived"):
  where Garmin's measured VO2max sits in the Cooper Institute bands.
Rows the athlete logged by hand are tagged self-reported in the same way.

One page load asks for the same Garmin record from several routes at once
(readiness alone is wanted by four of them). The client is therefore fitted
with a short-lived shared read cache (`_install_read_cache`): the first caller
fetches, callers that arrive meanwhile wait for that answer, and nobody asks
Garmin twice inside the window. Only idempotent reads are shared; writes and
single-activity reads always go to Garmin.
"""
from __future__ import annotations

import copy
import datetime
import pickle
import threading
import time
import weakref
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from . import config

_client: Any = None
_lock = threading.Lock()
_legacy: Any = None
_legacy_lock = threading.Lock()
_legacy_failure: dict[str, Any] = {"until": 0.0, "error": ""}
_LEGACY_RETRY_S = 60


# --- Shared read cache ---------------------------------------------------------
# Seconds an answer is shared for. Today's records move during the day, so they
# are held briefly; a slow-moving record (VO2max, FTP, predictions) is held
# longer. A method that is not listed is never cached.
_READ_TTL_S: dict[str, int] = {
    "get_activities": 60,
    "get_training_readiness": 60,
    "get_training_status": 120,
    "get_sleep_data": 120,
    "get_hrv_data": 120,
    "get_body_battery": 60,
    "get_rhr_day": 120,
    "get_all_day_stress": 60,
    "get_spo2_data": 300,
    "get_stats": 60,
    "get_user_summary": 60,
    "get_respiration_data": 300,
    "get_max_metrics": 900,
    "get_cycling_ftp": 900,
    "get_race_predictions": 900,
    "get_fitnessage_data": 300,
}
# A record for a finished day no longer changes much: yesterday can still take a
# late sync, anything older is settled.
_READ_TTL_YESTERDAY_S = 30 * 60
_READ_TTL_SETTLED_S = 6 * 60 * 60
# A failed read is remembered this long, so the callers queued behind it get the
# same failure instead of each waiting out their own timeout.
_READ_ERROR_TTL_S = 5
_READ_CACHE_MAX = 512
_ISO_DATE_LEN = 10


class _Slot:
    __slots__ = ("lock", "mono", "wall", "ttl", "blob", "value", "error")

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.mono = self.wall = 0.0
        self.ttl = 0.0
        self.blob: bytes | None = None
        self.value: Any = None
        self.error: BaseException | None = None

    def fresh(self) -> bool:
        """Inside its window on both clocks.

        A suspended machine wakes with a monotonic clock that did not move, so
        the wall clock is checked too: either one out of range means stale.
        """
        if self.ttl <= 0:
            return False
        mono_age = time.monotonic() - self.mono
        wall_age = time.time() - self.wall
        return 0 <= mono_age < self.ttl and 0 <= wall_age < self.ttl


class _ReadCache:
    """Short-lived shared answers to idempotent Garmin reads, one fetch per key."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._slots: dict[Any, _Slot] = {}
        self.hits = 0
        self.misses = 0

    def _slot(self, key: Any) -> _Slot:
        with self._guard:
            slot = self._slots.get(key)
            if slot is None:
                if len(self._slots) >= _READ_CACHE_MAX:
                    for stale in [k for k, v in self._slots.items() if not v.fresh()]:
                        del self._slots[stale]
                    if len(self._slots) >= _READ_CACHE_MAX:
                        self._slots.clear()
                slot = self._slots[key] = _Slot()
            return slot

    def peek(self, key: Any) -> tuple[bool, Any]:
        """A fresh, successful answer for `key` if one is held. Never fetches."""
        with self._guard:
            slot = self._slots.get(key)
        if slot is None or slot.error is not None or not slot.fresh():
            return False, None
        with slot.lock:
            if slot.error is not None or not slot.fresh():
                return False, None
            return True, self._copy(slot)

    @staticmethod
    def _copy(slot: _Slot) -> Any:
        # Callers get their own copy, so one of them editing a record in place
        # cannot change what the next one reads.
        return pickle.loads(slot.blob) if slot.blob is not None else slot.value

    def fresh_keys(self) -> list[Any]:
        with self._guard:
            return [k for k, v in self._slots.items() if v.error is None and v.fresh()]

    def get(self, key: Any, ttl: float, fetch: Callable[[], Any]) -> Any:
        slot = self._slot(key)
        with slot.lock:
            if slot.fresh():
                self.hits += 1
                if slot.error is not None:
                    raise slot.error
                return self._copy(slot)
            self.misses += 1
            try:
                value = fetch()
            except Exception as exc:
                slot.blob, slot.value, slot.error = None, None, exc
                slot.mono, slot.wall, slot.ttl = time.monotonic(), time.time(), _READ_ERROR_TTL_S
                raise
            try:
                slot.blob, slot.value = pickle.dumps(value, pickle.HIGHEST_PROTOCOL), None
            except Exception:  # noqa: BLE001 - not copyable; share the object itself
                slot.blob, slot.value = None, value
            slot.error = None
            slot.mono, slot.wall, slot.ttl = time.monotonic(), time.time(), float(ttl)
            return value

    def clear(self) -> None:
        with self._guard:
            self._slots.clear()


_READ_CACHES: "weakref.WeakSet[_ReadCache]" = weakref.WeakSet()
_READ_CACHES_LOCK = threading.Lock()


def _read_ttl(name: str, args: tuple[Any, ...]) -> float:
    """How long this answer may be shared: longer once every date asked for is past."""
    ttl = float(_READ_TTL_S[name])
    dates: list[datetime.date] = []
    for arg in args:
        if isinstance(arg, str) and len(arg) == _ISO_DATE_LEN:
            try:
                dates.append(datetime.date.fromisoformat(arg))
            except ValueError:
                continue
    if not dates:
        return ttl
    today = config.local_today()
    newest = max(dates)
    if newest < today - datetime.timedelta(days=1):
        return max(ttl, _READ_TTL_SETTLED_S)
    if newest < today:
        return max(ttl, _READ_TTL_YESTERDAY_S)
    return ttl


def _memoised_read(name: str, original: Callable[..., Any], cache: _ReadCache) -> Callable[..., Any]:
    def read(*args: Any, **kwargs: Any) -> Any:
        try:
            key = (name, args, tuple(sorted(kwargs.items())))
            hash(key)
        except TypeError:
            return original(*args, **kwargs)
        if name == "get_activities" and not kwargs:
            # A shorter newest-first page is the front of a longer one already held.
            start = args[0] if args else 0
            limit = args[1] if len(args) > 1 else 20
            if start == 0 and len(args) <= 2 and isinstance(limit, int):
                for held in cache.fresh_keys():
                    if (isinstance(held, tuple) and held[0] == name and not held[2]
                            and len(held[1]) == 2 and held[1][0] == 0
                            and isinstance(held[1][1], int) and held[1][1] >= limit):
                        found, rows = cache.peek(held)
                        if found and isinstance(rows, list):
                            cache.hits += 1
                            return rows[:limit]
        return cache.get(key, _read_ttl(name, args), lambda: original(*args, **kwargs))
    read.__name__ = name
    read.__wrapped__ = original  # type: ignore[attr-defined]
    return read


def _install_read_cache(client: Any) -> Any:
    """Fit `client` with the shared read cache and return it.

    Only methods the client's own class defines are wrapped. The hybrid's
    pass-through reads are therefore wrapped on the `garminconnect` client they
    resolve to, and a stand-in object (a test double, a sentinel) is left alone.
    """
    if client is None or getattr(client, "_tc_read_cache", None) is not None:
        return client
    cache = _ReadCache()
    wrapped = 0
    for name in _READ_TTL_S:
        if not callable(getattr(type(client), name, None)):
            continue
        try:
            setattr(client, name, _memoised_read(name, getattr(client, name), cache))
            wrapped += 1
        except Exception:  # noqa: BLE001 - a client that refuses attributes stays uncached
            continue
    if wrapped:
        try:
            client._tc_read_cache = cache
        except Exception:  # noqa: BLE001
            pass
        with _READ_CACHES_LOCK:
            _READ_CACHES.add(cache)
    return client


def invalidate_read_caches() -> None:
    """Forget every shared Garmin answer, so the next read goes to Garmin.

    For an explicit refresh (the athlete pulled to refresh) and for a machine
    that has just been resumed. Ordinary reads should let the windows run.
    """
    with _READ_CACHES_LOCK:
        caches = list(_READ_CACHES)
    for cache in caches:
        cache.clear()
    _FITNESS_AGE_CACHE.update({"val": None, "ts": 0.0})
    _WEIGHT_CACHE.update({"val": None, "ts": 0.0})
    with _HISTORY_LOCK:
        _HISTORY.update({"client": None, "head": None, "rows": [], "reach": None,
                         "exhausted": False, "mono": 0.0, "wall": 0.0})
    try:
        from . import strava_source
        strava_source.reset_cache(recent_only=True)
    except Exception:  # noqa: BLE001 - the backup source never blocks a refresh
        pass


def read_cache_stats() -> dict[str, int]:
    """Hits and misses since start, for `/api/health`."""
    with _READ_CACHES_LOCK:
        caches = list(_READ_CACHES)
    return {"hits": sum(c.hits for c in caches), "misses": sum(c.misses for c in caches)}


def _today() -> str:
    return config.local_today().isoformat()


def _days_back(n: int) -> str:
    return (config.local_today() - datetime.timedelta(days=n)).isoformat()


_WEIGHT_CACHE: dict[str, Any] = {"val": None, "ts": 0.0}
_WEIGHT_CACHE_TTL_S = 300


def get_weight_kg() -> dict[str, Any] | None:
    """Latest dated Garmin weight entry, converted from grams to kilograms.

    A short cache avoids repeatedly scanning a year of body-composition data,
    while allowing a newly logged weight to reach Coach within five minutes.
    The athlete manually maintains this value in Garmin, so its provenance is
    self-reported via Garmin rather than a device measurement. ``None`` means no
    dated entry was available; an aggregate average is intentionally not
    presented as the latest weight.
    """
    now = time.time()
    # A fresh cached miss is meaningful too. Without this timestamp check, a
    # missing entry or transient Garmin error would trigger another 365-day scan
    # every time Coach and Fuel ask during the same request.
    if _WEIGHT_CACHE["ts"] > 0 and (now - _WEIGHT_CACHE["ts"]) < _WEIGHT_CACHE_TTL_S:
        return _WEIGHT_CACHE["val"]
    out = None
    try:
        c = get_client()
        bc = c.get_body_composition(_days_back(365), _today()) or {}
        entries = [e for e in (bc.get("dateWeightList") or [])
                   if e.get("weight") and e.get("calendarDate")]
        entries.sort(key=lambda e: e.get("calendarDate") or "")
        latest = entries[-1] if entries else None
        w = (latest or {}).get("weight")
        if isinstance(w, (int, float)) and w > 0:
            kg = round(w / 1000.0, 3)
            lb = round(kg * 2.2046, 1)
            out = {"kg": kg, "lb": lb,
                   "as_of": (latest or {}).get("calendarDate"),
                   "source": "self-reported", "provider": "Garmin",
                   "source_detail": "athlete-maintained Garmin weight entry",
                   "conversion": (f"{w:g} g / 1000 g/kg = {kg:g} kg; "
                                  f"{kg:g} kg x 2.2046 lb/kg = {lb:g} lb")}
    except Exception:
        out = None
    _WEIGHT_CACHE["val"] = out
    _WEIGHT_CACHE["ts"] = now
    return out


def _login() -> Any:
    """Authenticated `garminconnect` client, token-first then credential fallback."""
    from garminconnect import Garmin

    import os
    token_store = os.path.normpath(os.path.expanduser(config.GARMIN_TOKENSTORE))

    # 1) Resume from cached OAuth token (no creds needed once logged in).
    try:
        c = Garmin()
        c.login(token_store)
        c.get_full_name()
        return c
    except Exception:
        pass

    # 2) Credential login (refreshes the cached token).
    email = config._get("GARMIN_EMAIL")
    password = config._get("GARMIN_PASSWORD")
    if not email or not password:
        raise RuntimeError(
            "Garmin token resume failed and GARMIN_EMAIL/PASSWORD not set. "
            "Run the one-time login: ./.venv/bin/python -m app.login"
        )
    c = Garmin(email=email, password=password)
    c.login(token_store)
    return c


def _legacy_client() -> Any:
    """The `garminconnect` client behind the hybrid, logged in the first time it is needed.

    With the official API serving the wellness reads, a broken unofficial login
    must not take those down with it, so the login waits until something only
    `garminconnect` can do is asked for. A failed login is remembered briefly:
    readiness asks from several threads at once and each would otherwise start
    its own sign-in.
    """
    global _legacy
    with _legacy_lock:
        if _legacy is not None:
            return _legacy
        now = time.monotonic()
        if now < _legacy_failure["until"]:
            raise RuntimeError(_legacy_failure["error"])
        try:
            _legacy = _install_read_cache(_login())
        except Exception as exc:
            _legacy_failure["until"] = now + _LEGACY_RETRY_S
            _legacy_failure["error"] = str(exc) or type(exc).__name__
            raise
        return _legacy


def get_client() -> Any:
    """The Garmin client every pull goes through.

    With `GARMIN_PERSONAL_API_KEY` set this is the hybrid: Garmin's official
    Personal API for the reads it publishes, `garminconnect` for the rest
    (see `garmin_personal`). Without the key it is the `garminconnect` client,
    exactly as before.
    """
    global _client
    with _lock:
        if _client is not None:
            return _client
        from . import garmin_personal
        if garmin_personal.enabled():
            _client = _install_read_cache(garmin_personal.HybridClient(_legacy_client))
        else:
            _client = _install_read_cache(_login())
        return _client


def display_name() -> str | None:
    """A first name to greet the athlete with, or None.

    `ATHLETE_NAME` wins when it is set. Otherwise the name on the Garmin account
    is used, but only if a `garminconnect` session is already open: a greeting
    is never worth a login.
    """
    configured = (config.ATHLETE_NAME or "").strip()
    if configured:
        return configured.split()[0][:40]
    for candidate in (_legacy, _client):
        full = getattr(candidate, "__dict__", {}).get("full_name") if candidate is not None else None
        if isinstance(full, str) and full.strip():
            return full.split()[0][:40]
    return None


def _safe(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except Exception:
        return None


def _iso_now() -> str:
    """Local fetch timestamp used to distinguish retrieval time from data time."""
    return config.local_now().isoformat(timespec="seconds")


def _as_local_datetime(value: Any) -> datetime.datetime | None:
    """Parse Garmin ISO or epoch timestamps into the configured local timezone."""
    if value is None or isinstance(value, bool):
        return None
    local_tz = config.local_now().tzinfo
    if isinstance(value, (int, float)):
        seconds = float(value) / 1000.0 if abs(float(value)) > 10_000_000_000 else float(value)
        try:
            return datetime.datetime.fromtimestamp(seconds, tz=local_tz)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=local_tz)
    return parsed.astimezone(local_tz)


def _source_date(record: dict[str, Any] | None) -> str | None:
    """Extract a provider date; never substitute the date that was queried."""
    if not isinstance(record, dict):
        return None
    for key in ("calendarDate", "date"):
        value = record.get(key)
        if isinstance(value, datetime.date):
            return value.isoformat()
        if value:
            try:
                return datetime.date.fromisoformat(str(value)[:10]).isoformat()
            except ValueError:
                pass
    for key in ("timestampLocal", "timestamp", "lastUpdatedTimestamp"):
        parsed = _as_local_datetime(record.get(key))
        if parsed is not None:
            return parsed.date().isoformat()
    return None


def _source_timestamp(record: dict[str, Any] | None) -> str | None:
    if not isinstance(record, dict):
        return None
    for key in ("timestampLocal", "timestamp", "lastUpdatedTimestamp"):
        value = record.get(key)
        parsed = _as_local_datetime(value)
        if parsed is not None:
            return parsed.isoformat(timespec="seconds")
    return None


def _freshness(*, source_date: str | None, expected_date: str, fetched_at: str,
               endpoint: str, source_timestamp: str | None = None) -> dict[str, Any]:
    if source_date == expected_date:
        state, reason = "current", "Garmin source date matches the local date"
    elif source_date:
        state, reason = "stale", f"Garmin returned {source_date} for local date {expected_date}"
    else:
        state, reason = "unknown", "Garmin did not provide a verifiable source date"
    result: dict[str, Any] = {
        "state": state,
        "is_current": state == "current",
        "source_date": source_date,
        "expected_date": expected_date,
        "source_timestamp": source_timestamp,
        "fetched_at": fetched_at,
        "provider": "Garmin",
        "endpoint": endpoint,
        "reason": reason,
    }
    source_dt = _as_local_datetime(source_timestamp)
    fetched_dt = _as_local_datetime(fetched_at)
    if source_dt is not None and fetched_dt is not None:
        result["age_minutes_at_fetch"] = round(max(0.0, (fetched_dt - source_dt).total_seconds()) / 60, 1)
    return result


def _record_sort_key(record: dict[str, Any]) -> tuple[str, float, int]:
    stamp = _as_local_datetime(
        record.get("timestampLocal") or record.get("timestamp") or record.get("lastUpdatedTimestamp")
    )
    return (_source_date(record) or "", stamp.timestamp() if stamp else 0.0,
            1 if record.get("primaryTrainingDevice") else 0)


def _newest_record(mapping: Any) -> dict[str, Any]:
    values = list(mapping.values()) if isinstance(mapping, dict) else (
        mapping if isinstance(mapping, list) else []
    )
    rows = [row for row in values if isinstance(row, dict)]
    return max(rows, key=_record_sort_key) if rows else {}


def get_readiness() -> dict[str, Any]:
    """This-morning recovery panel. Each field tagged; missing → listed."""
    c = get_client()
    today, yest = _today(), _days_back(1)
    fetched_at = _iso_now()
    missing: list[str] = []

    with ThreadPoolExecutor(max_workers=7) as ex:
        f_tr = ex.submit(_safe, lambda: c.get_training_readiness(today))
        # Garmin keys "last night's" sleep under the wake-up date (today), not
        # the date you fell asleep — querying `yest` returns the night before.
        f_sleep = ex.submit(_safe, lambda: c.get_sleep_data(today))
        f_hrv = ex.submit(_safe, lambda: c.get_hrv_data(today))
        f_bb = ex.submit(_safe, lambda: c.get_body_battery(yest, today))
        f_rhr = ex.submit(_safe, lambda: c.get_rhr_day(today))
        f_stress = ex.submit(_safe, lambda: c.get_all_day_stress(today))
        f_spo2 = ex.submit(_safe, lambda: c.get_spo2_data(today))

    # training readiness — Garmin returns MULTIPLE readings through the day, each
    # tagged with an inputContext. Garmin may add a lower post-workout reset,
    # but the endpoint can lag activity sync. We split and date-check them:
    #   • "Recovery"  = the post-sleep wake-up value (stable for the day, WHOOP-style)
    #   • "current"   = the most recent reading (reflects post-exercise depletion)
    tr_raw = f_tr.result()
    tr_list = tr_raw if isinstance(tr_raw, list) else ([tr_raw] if isinstance(tr_raw, dict) else [])
    tr_list = [x for x in tr_list if isinstance(x, dict) and x.get("score") is not None]
    # The endpoint is date-scoped, but Garmin can briefly return its last known
    # record while a new day or post-workout reset is still syncing. Only a
    # provider-dated record for the requested local day is eligible as current.
    current_day = [x for x in tr_list if _source_date(x) == today]
    wake = next((x for x in current_day if x.get("inputContext") == "AFTER_WAKEUP_RESET"), None)
    if wake is None and current_day:                   # fallback: the day's peak reading
        wake = max(current_day, key=lambda x: x.get("score") or 0)
    current = max(current_day, key=_record_sort_key) if current_day else {}
    wake = wake or {}
    fallback = max(tr_list, key=_record_sort_key) if tr_list else {}
    wake_source = wake or fallback
    current_source = current or fallback
    wake_date = _source_date(wake_source)
    current_date = _source_date(current_source)
    wake_timestamp = _source_timestamp(wake_source)
    current_timestamp = _source_timestamp(current_source)
    # `training_readiness` is the MORNING recovery — the value that should drive
    # training decisions and displays ("how recovered you woke up").
    readiness = {
        "score": wake.get("score"),
        "level": wake.get("level"),
        "feedback": wake.get("feedbackShort"),
        "sleep_score_factor_pct": wake.get("sleepScoreFactorPercent"),
        "as_of": wake_timestamp,
        "source_date": wake_date,
        "freshness": _freshness(
            source_date=wake_date, expected_date=today, fetched_at=fetched_at,
            endpoint="training-readiness", source_timestamp=wake_timestamp,
        ),
    }
    current_readiness = {
        "score": current.get("score"),
        "level": current.get("level"),
        "feedback": current.get("feedbackShort"),
        "as_of": current_timestamp,
        "source_date": current_date,
        "input_context": current.get("inputContext"),
        "is_post_exercise": current.get("inputContext") == "AFTER_POST_EXERCISE_RESET",
        "freshness": _freshness(
            source_date=current_date, expected_date=today, fetched_at=fetched_at,
            endpoint="training-readiness", source_timestamp=current_timestamp,
        ),
    }
    if readiness["score"] is None:
        missing.append("training_readiness")
    if current_readiness["score"] is None:
        missing.append("current_readiness")

    # sleep (last night)
    sleep = _sleep_summary(f_sleep.result(), today)
    if sleep["hours"] is None:
        missing.append("sleep")

    # HRV
    hrv = _hrv_summary(f_hrv.result())
    if hrv["last_night_ms"] is None:
        missing.append("hrv")
    hrv["series_7d"] = _safe(lambda: get_hrv_series(7, tonight=hrv["last_night_ms"])["points"])

    # body battery
    bb_raw = f_bb.result()
    bb_latest = bb_raw[-1] if isinstance(bb_raw, list) and bb_raw else {}
    # The per-day "highestBatteryLevel"/"lowestBatteryLevel" keys are often null;
    # derive current/high/low from the intraday samples instead.
    levels = [pt[1] for pt in (bb_latest.get("bodyBatteryValuesArray") or [])
              if isinstance(pt, list) and len(pt) > 1 and isinstance(pt[1], (int, float))]
    body_battery = {
        "current": levels[-1] if levels else None,
        "charged": bb_latest.get("charged"),
        "drained": bb_latest.get("drained"),
        "highest": max(levels) if levels else bb_latest.get("highestBatteryLevel"),
        "lowest": min(levels) if levels else bb_latest.get("lowestBatteryLevel"),
    }
    if body_battery["charged"] is None:
        missing.append("body_battery")

    # resting HR (correct endpoint)
    rhr_val = None
    try:
        rhr_val = f_rhr.result()["allMetrics"]["metricsMap"]["WELLNESS_RESTING_HEART_RATE"][0]["value"]
        rhr_val = int(rhr_val) if isinstance(rhr_val, (int, float)) else None
    except (KeyError, TypeError, IndexError):
        rhr_val = None
    if rhr_val is None:
        missing.append("resting_hr")

    # stress
    ss = f_stress.result() or {}
    stress = {"avg": ss.get("avgStressLevel"), "max": ss.get("maxStressLevel")}
    if stress["avg"] is None:
        missing.append("stress")

    # spo2 (optional)
    sp = f_spo2.result() or {}
    spo2 = {"avg": sp.get("averageSpO2"), "lowest": sp.get("lowestSpO2")}

    return {
        "date": today,
        "fetched_at": fetched_at,
        "source": "measured",
        "provider": "Garmin",
        "training_readiness": readiness,      # morning post-sleep recovery (stable)
        "current_readiness": current_readiness,  # latest snapshot; post-exercise when verified
        "sleep": sleep,
        "hrv": hrv,
        "body_battery": body_battery,
        "resting_hr_bpm": rhr_val,
        "stress": stress,
        "spo2": spo2,
        "missing": missing,
        "one_line": _readiness_one_line(readiness, sleep, hrv, body_battery),
    }


_SLEEP_STAGE = {0: "deep", 1: "light", 2: "rem", 3: "awake"}


def _hours(seconds: Any) -> float | None:
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds < 0:
        return None
    return round(seconds / 3600, 2)


def _gmt_to_local(value: Any) -> datetime.datetime | None:
    """A Garmin GMT stamp (epoch ms, or ISO text with no zone) in the athlete's zone."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return _as_local_datetime(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed.astimezone(config.local_now().tzinfo)


def _sleep_stages(raw: Any, dto: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The night as ordered stage blocks, when Garmin sends the level timeline."""
    levels = raw.get("sleepLevels") if isinstance(raw, dict) else None
    if not isinstance(levels, list):
        levels = dto.get("sleepLevels")
    if not isinstance(levels, list):
        return None
    blocks: list[dict[str, Any]] = []
    for level in levels:
        if not isinstance(level, dict):
            continue
        code = level.get("activityLevel")
        stage = _SLEEP_STAGE.get(int(code)) if isinstance(code, (int, float)) and not isinstance(code, bool) else None
        start = _gmt_to_local(level.get("startGMT"))
        end = _gmt_to_local(level.get("endGMT"))
        if stage is None or start is None or end is None or end <= start:
            continue
        blocks.append({
            "stage": stage,
            "start": start.isoformat(timespec="seconds"),
            "end": end.isoformat(timespec="seconds"),
            "minutes": round((end - start).total_seconds() / 60, 1),
        })
    blocks.sort(key=lambda b: b["start"])
    return blocks or None


def _sleep_summary(raw: Any, date: str) -> dict[str, Any]:
    """One night from Garmin's sleep record. A field Garmin did not send is None.

    `hours`, `score`, `deep_h` and `rem_h` are what this has always returned. The
    rest is detail for the Sleep screen: `bedtime` and `wake_time` are local ISO
    stamps, `stages` is the stage timeline, `awakenings` is Garmin's own count.
    Two values are worked out here from measured ones and say so in
    `derived`: `efficiency_pct` (time asleep over time in bed) and
    `pct_of_need` (time asleep over Garmin's sleep need for the night).
    """
    dto = (raw.get("dailySleepDTO") or {}) if isinstance(raw, dict) else {}
    if not isinstance(dto, dict):
        dto = {}
    secs = dto.get("sleepTimeSeconds")
    asleep = secs if isinstance(secs, (int, float)) and not isinstance(secs, bool) and secs > 0 else None
    scores = dto.get("sleepScores") or {}
    overall = scores.get("overall") if isinstance(scores, dict) else None

    start = _gmt_to_local(dto.get("sleepStartTimestampGMT"))
    end = _gmt_to_local(dto.get("sleepEndTimestampGMT"))
    in_bed_s = (end - start).total_seconds() if start and end and end > start else None
    stages = _sleep_stages(raw, dto)

    awakenings = dto.get("awakeCount")
    if isinstance(awakenings, bool) or not isinstance(awakenings, (int, float)):
        # No count from Garmin: the timeline's awake blocks are the same thing.
        awakenings = sum(1 for b in stages if b["stage"] == "awake") if stages else None
    else:
        awakenings = int(awakenings)

    need = dto.get("sleepNeed") if isinstance(dto.get("sleepNeed"), dict) else {}
    need_min = need.get("actual") or need.get("baseline")
    need_min = need_min if isinstance(need_min, (int, float)) and not isinstance(need_min, bool) and need_min > 0 else None

    derived: list[str] = []
    efficiency = None
    if asleep and in_bed_s:
        efficiency = max(0, min(100, round(asleep / in_bed_s * 100)))
        derived.append("efficiency_pct")
    pct_of_need = None
    if asleep and need_min:
        pct_of_need = round(asleep / 60 / need_min * 100)
        derived.append("pct_of_need")

    def number(value: Any) -> Any:
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    top = raw if isinstance(raw, dict) else {}

    def either(key: str) -> Any:
        # garminconnect puts these beside the DTO; the official record is the DTO.
        value = number(top.get(key))
        return value if value is not None else number(dto.get(key))

    return {
        "hours": round(asleep / 3600, 2) if asleep else None,
        "score": overall.get("value") if isinstance(overall, dict) else None,
        "deep_h": round((dto.get("deepSleepSeconds") or 0) / 3600, 2) if dto else None,
        "rem_h": round((dto.get("remSleepSeconds") or 0) / 3600, 2) if dto else None,
        "date": date,
        "light_h": _hours(dto.get("lightSleepSeconds")),
        "awake_h": _hours(dto.get("awakeSleepSeconds")),
        "bedtime": start.isoformat(timespec="minutes") if start else None,
        "wake_time": end.isoformat(timespec="minutes") if end else None,
        "time_in_bed_h": round(in_bed_s / 3600, 2) if in_bed_s else None,
        "efficiency_pct": efficiency,
        "awakenings": awakenings,
        "restless_moments": either("restlessMomentsCount"),
        "need_h": round(need_min / 60, 2) if need_min else None,
        "need_baseline_h": (round(need["baseline"] / 60, 2)
                            if number(need.get("baseline")) else None),
        "pct_of_need": pct_of_need,
        "stages": stages,
        "avg_sleep_stress": number(dto.get("avgSleepStress")),
        "avg_respiration_brpm": number(dto.get("averageRespirationValue")),
        "avg_overnight_hrv_ms": either("avgOvernightHrv"),
        "derived": derived,
    }


def get_sleep_detail(date: str | None = None) -> dict[str, Any]:
    """The night that ended on `date` (default today), with the stage timeline.

    Same record and same shape as `get_readiness()["sleep"]`; use this when only
    sleep is wanted, or for another night.

    Garmin's official daily record can come without the stage timeline. When it
    does, the fuller `garminconnect` record for the same night is read once and
    used to fill only what is still empty. Nothing already read is replaced.
    """
    day = date or _today()
    c = get_client()
    out = _sleep_summary(_safe(lambda: c.get_sleep_data(day)), day)
    if out["stages"] is None and out["hours"] is not None:
        from . import garmin_personal
        if isinstance(c, garmin_personal.HybridClient):
            fuller = _sleep_summary(_safe(lambda: _legacy_client().get_sleep_data(day)), day)
            if fuller["stages"]:
                filled = [key for key, value in fuller.items()
                          if key != "derived" and out.get(key) is None and value is not None]
                for key in filled:
                    out[key] = fuller[key]
                out["derived"] = sorted(set(out["derived"])
                                        | (set(fuller["derived"]) & set(filled)))
    out.update({"source": "measured", "provider": "Garmin", "fetched_at": _iso_now()})
    return out


def _hrv_summary(raw: Any) -> dict[str, Any]:
    """Last night's HRV with Garmin's own balanced range for this athlete."""
    hs = (raw.get("hrvSummary") or {}) if isinstance(raw, dict) else {}
    if not isinstance(hs, dict):
        hs = {}
    base = hs.get("baseline") if isinstance(hs.get("baseline"), dict) else {}
    return {
        "last_night_ms": hs.get("lastNightAvg"),
        "weekly_ms": hs.get("weeklyAvg"),
        "status": hs.get("status"),
        "five_min_high_ms": hs.get("lastNight5MinHigh"),
        "baseline_low_ms": base.get("balancedLow"),
        "baseline_high_ms": base.get("balancedUpper"),
        "feedback": hs.get("feedbackPhrase"),
    }


# Days Garmin has already been asked about and had no overnight HRV for (watch
# not worn). Asking again every page load would never fill them.
_HRV_ASKED: dict[str, float] = {}
_HRV_ASK_AGAIN_S = 6 * 60 * 60


def get_hrv_series(days: int = 7, *, fill_gaps: bool = False,
                   tonight: Any = None) -> dict[str, Any]:
    """Overnight HRV for the last `days` local days, oldest first, today last.

    Values come from the daily snapshots the app already stores. A day with no
    stored value is None, never interpolated. With `fill_gaps=True` the missing
    past days are asked of Garmin once and stored, so the next read has them.
    `tonight` is last night's value when the caller has just read it.
    """
    from . import db
    days = max(1, min(int(days), 60))
    today = config.local_today()
    wanted = [(today - datetime.timedelta(days=n)).isoformat() for n in range(days - 1, -1, -1)]
    stored = {row["date"]: row.get("hrv_ms") for row in db.get_wellness(days)}
    values: dict[str, Any] = {d: stored.get(d) for d in wanted}
    if isinstance(tonight, (int, float)) and not isinstance(tonight, bool):
        values[wanted[-1]] = tonight
    if fill_gaps:
        c = get_client()
        now = time.time()
        for d in wanted[:-1]:
            if values[d] is not None or now - _HRV_ASKED.get(d, 0.0) < _HRV_ASK_AGAIN_S:
                continue
            _HRV_ASKED[d] = now
            raw = _safe(lambda dd=d: c.get_hrv_data(dd))
            value = _hrv_summary(raw)["last_night_ms"]
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                values[d] = value
                _safe(lambda dd=d, v=value: db.upsert_wellness(dd, {"hrv_ms": v}))
    return {
        "period_days": days,
        "points": [{"date": d, "hrv_ms": values[d]} for d in wanted],
        "missing_dates": [d for d in wanted if values[d] is None],
        "source": "measured", "provider": "Garmin",
    }


def _readiness_one_line(readiness, sleep, hrv, bb) -> str:
    """Deterministic plain-language read (the coach LLM can override later)."""
    score = readiness.get("score")
    hrv_status = (hrv.get("status") or "").upper()
    sl = sleep.get("hours")
    bad_signals = []
    if isinstance(score, (int, float)) and score < 40:
        bad_signals.append("low readiness")
    if hrv_status in ("UNBALANCED", "LOW", "POOR"):
        bad_signals.append("suppressed HRV")
    if isinstance(sl, (int, float)) and sl < 6:
        bad_signals.append("short sleep")
    if bad_signals:
        return f"Back off today — {', '.join(bad_signals)}."
    if isinstance(score, (int, float)) and score >= 70:
        return "Recovered, green light."
    if score is None:
        return "Readiness data missing — judge by feel and recent load."
    return "Moderate — train as planned but keep intensity honest."


def _scan_vo2max(c: Any) -> tuple[float | None, float | None, str | None, bool]:
    """Newest run and bike VO2max in the last three weeks, the run's date, and
    whether every day asked for answered.

    A day that raised is not a day without a reading: it could have held a newer
    one, so the caller must not treat the result as Garmin's full answer.
    """
    today = config.local_today()
    vo2_run = vo2_bike = vo2_as_of = None
    answered = True
    for i in range(0, 21):
        d = (today - datetime.timedelta(days=i)).isoformat()
        try:
            raw = c.get_max_metrics(d)
        except Exception:
            answered = False
            continue
        if isinstance(raw, list) and raw:
            generic = (raw[0] or {}).get("generic") or {}
            cycling = (raw[0] or {}).get("cycling") or {}
            run = generic.get("vo2MaxPreciseValue") or generic.get("vo2MaxValue")
            bike = (cycling.get("vo2MaxPreciseValue") or cycling.get("vo2MaxValue")) if isinstance(cycling, dict) else None
            if run and vo2_run is None:
                vo2_run, vo2_as_of = round(run, 1), generic.get("calendarDate") or d
            if bike and vo2_bike is None:
                vo2_bike = round(bike, 1)
            if vo2_run is not None and vo2_bike is not None:
                break
    return vo2_run, vo2_bike, vo2_as_of, answered


def _latest_vo2max(c: Any) -> tuple[float | None, float | None, str | None]:
    """Newest run and bike VO2max in the last three weeks, with the run's date."""
    return _scan_vo2max(c)[:3]


_FITNESS_AGE_CACHE: dict[str, Any] = {"val": None, "ts": 0.0}
_FITNESS_AGE_TTL_S = 300
# A record with one read failed is kept only as long as a failed login is
# remembered: long enough not to hammer a struggling Garmin, short enough that
# the card is right again soon after Garmin is.
_FITNESS_AGE_PARTIAL_TTL_S = _LEGACY_RETRY_S
_FITNESS_AGE_SOURCE = "measured; estimate and VO2max rating derived where tagged"


def get_fitness_age() -> dict[str, Any]:
    """Garmin's fitness age, or why there is none, with VO2max on Garmin's scale.

    Garmin starts fitness age at 20; a younger athlete gets a reason instead of
    a number. When Garmin has none, ``fitness_age.normalise`` adds a separate,
    labelled ``estimate`` from VO2max and leaves ``fitness_age`` empty.

    ``reads`` says whether each of the two Garmin reads answered or failed. A
    failed read and an empty answer both leave a field empty, but only a record
    built from two answers is kept for the full cache time.
    """
    from . import coaching_contract, fitness_age
    now = time.time()
    cached = _FITNESS_AGE_CACHE
    if cached["val"] is not None and now - cached["ts"] < cached.get("ttl", _FITNESS_AGE_TTL_S):
        return copy.deepcopy(cached["val"])
    c = get_client()
    try:
        raw, age_answered = c.get_fitnessage_data(_today()), True
    except Exception:
        raw, age_answered = None, False
    try:
        vo2_run, vo2_bike, vo2_as_of, vo2_answered = _scan_vo2max(c)
    except Exception:
        vo2_run = vo2_bike = vo2_as_of = None
        vo2_answered = False
    athlete = coaching_contract.ATHLETE_CONSTANTS
    out = fitness_age.normalise(raw, age=athlete.get("age"), sex=athlete.get("sex"),
                                vo2=vo2_run, vo2_bike=vo2_bike, vo2_as_of=vo2_as_of)
    out.update({
        # Garmin's fields are Garmin's; the estimate and the rating tag themselves.
        "source": _FITNESS_AGE_SOURCE, "provider": "Garmin", "fetched_at": _iso_now(),
        "reads": {"fitness_age": "answered" if age_answered else "failed",
                  "vo2max": "answered" if vo2_answered else "failed"},
    })
    if age_answered and vo2_answered:
        ttl = _FITNESS_AGE_TTL_S
    elif age_answered or vo2_answered:
        ttl = min(_FITNESS_AGE_PARTIAL_TTL_S, _LEGACY_RETRY_S)
    else:
        ttl = 0          # nothing answered, nothing worth keeping
    if ttl:
        _FITNESS_AGE_CACHE.update({"val": copy.deepcopy(out), "ts": now, "ttl": ttl})
    return out


def get_fitness_markers() -> dict[str, Any]:
    """VO2max (run + bike, scanned to latest available), FTP, race predictions."""
    c = get_client()
    vo2_run, vo2_bike, vo2_as_of = _latest_vo2max(c)

    ftp = _safe(lambda: c.get_cycling_ftp())
    ftp_w = None
    if isinstance(ftp, dict):
        ftp_w = ftp.get("functionalThresholdPower") or ftp.get("ftp")
    elif isinstance(ftp, (int, float)):
        ftp_w = int(ftp)

    rp = _safe(lambda: c.get_race_predictions())
    item = rp[-1] if isinstance(rp, list) and rp else (rp if isinstance(rp, dict) else {})
    def hms(s):
        if not isinstance(s, (int, float)) or s <= 0:
            return None
        h, r = divmod(int(s), 3600); m, sec = divmod(r, 60)
        return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"
    race_pred = {k2: hms(item.get(k1)) for k1, k2 in
                 [("time5K", "5K"), ("time10K", "10K"), ("timeHalfMarathon", "Half"), ("timeMarathon", "Marathon")]
                 if item.get(k1)}

    return {
        "vo2_max_running": vo2_run,
        "vo2_max_cycling": vo2_bike,
        "vo2_as_of": vo2_as_of,
        "cycling_ftp_w": ftp_w,
        "race_predictions": race_pred or None,
    }


def get_training_load() -> dict[str, Any]:
    """Acute/chronic load, ACWR, and load-focus distribution vs Garmin targets."""
    c = get_client()
    today = _today()
    fetched_at = _iso_now()
    raw = _safe(lambda: c.get_training_status(today))
    out: dict[str, Any] = {"acute_load": None, "chronic_load": None, "load_ratio": None,
                           "acwr_status": None, "load_focus": None,
                           "source": "measured", "provider": "Garmin",
                           "fetched_at": fetched_at}
    if not isinstance(raw, dict):
        out["error"] = "training status unavailable (needs ~7 days on a compatible device)"
        out["freshness"] = _freshness(
            source_date=None, expected_date=today, fetched_at=fetched_at,
            endpoint="training-status",
        )
        out["load_focus_freshness"] = _freshness(
            source_date=None, expected_date=today, fetched_at=fetched_at,
            endpoint="training-load-balance",
        )
        return out
    status_record: dict[str, Any] = {}
    try:
        latest = (raw.get("mostRecentTrainingStatus") or {}).get("latestTrainingStatusData") or {}
        status_record = _newest_record(latest)
        atl = status_record.get("acuteTrainingLoadDTO") or {}
        out.update({
            "acute_load": atl.get("dailyTrainingLoadAcute"),
            "chronic_load": atl.get("dailyTrainingLoadChronic"),
            "load_ratio": atl.get("dailyAcuteChronicWorkloadRatio"),
            "acwr_status": atl.get("acwrStatus"),
        })
    except Exception:
        pass
    status_date = _source_date(status_record)
    status_timestamp = _source_timestamp(status_record)
    out["as_of"] = status_date
    out["source_timestamp"] = status_timestamp
    out["freshness"] = _freshness(
        source_date=status_date, expected_date=today, fetched_at=fetched_at,
        endpoint="training-status", source_timestamp=status_timestamp,
    )
    focus_record: dict[str, Any] = {}
    try:
        bal = (raw.get("mostRecentTrainingLoadBalance") or {}).get("metricsTrainingLoadBalanceDTOMap") or {}
        focus_record = _newest_record(bal)
        if focus_record:
            out["load_focus"] = {
                "aerobic_low": focus_record.get("monthlyLoadAerobicLow"),
                "aerobic_high": focus_record.get("monthlyLoadAerobicHigh"),
                "anaerobic": focus_record.get("monthlyLoadAnaerobic"),
                "aerobic_low_target": [focus_record.get("monthlyLoadAerobicLowTargetMin"), focus_record.get("monthlyLoadAerobicLowTargetMax")],
                "aerobic_high_target": [focus_record.get("monthlyLoadAerobicHighTargetMin"), focus_record.get("monthlyLoadAerobicHighTargetMax")],
                "anaerobic_target": [focus_record.get("monthlyLoadAnaerobicTargetMin"), focus_record.get("monthlyLoadAnaerobicTargetMax")],
                "feedback": focus_record.get("trainingBalanceFeedbackPhrase"),
            }
    except Exception:
        pass
    focus_date = _source_date(focus_record)
    focus_timestamp = _source_timestamp(focus_record)
    out["load_focus_as_of"] = focus_date
    out["load_focus_freshness"] = _freshness(
        source_date=focus_date, expected_date=today, fetched_at=fetched_at,
        endpoint="training-load-balance", source_timestamp=focus_timestamp,
    )
    return out


_SPORT_BUCKET = (
    ("swim", ("swim",)),
    ("bike", ("cycl", "bik", "virtual_ride")),
    ("run", ("run",)),
    ("strength", ("strength",)),
    ("brick", ("multi_sport", "multisport")),
)

# multisport child-leg details are immutable once recorded → cache per activity id
# so we don't re-fetch children on every get_recent_load call.
_MS_LEGS_CACHE: dict[Any, Any] = {}


def _multisport_legs(c: Any, parent_id: Any) -> list[dict[str, Any]] | None:
    """Per-leg HR/power/distance for a multisport (brick) activity — the parent
    summary has no aggregate averageHR, so we read it from the child activities."""
    if parent_id in _MS_LEGS_CACHE:
        return _MS_LEGS_CACHE[parent_id]
    legs: list[dict[str, Any]] = []
    try:
        detail = c.get_activity(parent_id)
        child_ids = ((detail or {}).get("metadataDTO") or {}).get("childIds") or []
    except Exception:
        child_ids = []
    for cid in child_ids:
        d = _safe(lambda cc=cid: c.get_activity(cc)) or {}
        s = d.get("summaryDTO") or {}
        tk = (d.get("activityTypeDTO") or {}).get("typeKey")
        leg = {
            "activity_id": cid,
            "sport": _bucket(tk, (d.get("activityDTO") or {}).get("activityName")), "type_key": tk,
            "minutes": round((s.get("duration") or 0) / 60, 1),
            "km": round((s.get("distance") or 0) / 1000, 2) if s.get("distance") else None,
            "hr_avg": int(s["averageHR"]) if isinstance(s.get("averageHR"), (int, float)) else None,
            "hr_max": int(s["maxHR"]) if isinstance(s.get("maxHR"), (int, float)) else None,
            "avg_power_w": int(s["averagePower"]) if isinstance(s.get("averagePower"), (int, float)) else None,
        }
        # A real T1/T2 transition is short. A "transition" leg with sustained
        # distance is actually riding/running (e.g. the athlete kept biking after a
        # mis-formatted workout dropped them into T2 early) — reclassify by speed so
        # it counts toward the right sport's volume, not "other".
        if "transition" in (tk or "") and leg["km"] and leg["minutes"] >= 5 and leg["km"] >= 2:
            kmh = leg["km"] / (leg["minutes"] / 60)
            if kmh >= 18:
                leg["sport"], leg["ride_through"] = "bike", True
            elif kmh >= 7:
                leg["sport"], leg["ride_through"] = "run", True
        spd = s.get("averageSpeed")
        if leg["sport"] == "run" and isinstance(spd, (int, float)) and spd > 0:
            sec = 1000.0 / spd
            leg["pace_min_km"] = f"{int(sec // 60)}:{int(sec % 60):02d}"
        legs.append(leg)
    result = legs or None
    _MS_LEGS_CACHE[parent_id] = result
    return result


import re as _re
# Stretch / yoga / mobility work must NOT count as a strength session (a 15-min
# Peloton stretch shouldn't tick off a planned lift). Matched on activity name or
# type key, since these often sync from Garmin as "strength_training".
_MOBILITY_RE = _re.compile(r"\b(stretch|yoga|mobility|pilates|foam[\s-]?roll|flexibility|meditat|breathwork|warm[\s-]?up|cool[\s-]?down)\b", _re.I)


def _is_mobility(name: str | None, type_key: str | None) -> bool:
    return bool(_MOBILITY_RE.search(f"{name or ''} {type_key or ''}"))


def _bucket(type_key: str | None, name: str | None = None) -> str:
    tk = (type_key or "").lower()
    for bname, keys in _SPORT_BUCKET:
        if any(k in tk for k in keys):
            # A "strength" bucket that's really stretching/yoga → mobility instead.
            if bname == "strength" and _is_mobility(name, type_key):
                return "mobility"
            return bname
    if _is_mobility(name, type_key):
        return "mobility"
    return "other"


def _start_delta_minutes(a: dict[str, Any], b: dict[str, Any]) -> float | None:
    """Absolute start delta, or None when either provider omitted local time."""
    left, right = a.get("start_local"), b.get("start_local")
    if not left or not right:
        return None
    try:
        la = datetime.datetime.fromisoformat(str(left).replace("Z", "+00:00"))
        rb = datetime.datetime.fromisoformat(str(right).replace("Z", "+00:00"))
        return abs((la - rb).total_seconds()) / 60
    except (TypeError, ValueError):
        return None


def _same_synced_session(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Conservative duplicate test for one workout synced by two recorders.

    Same-day doubles remain separate unless their start times and physiology are
    nearly identical. If start time is missing, require the normalized name too.
    """
    if a.get("manual") or b.get("manual"):
        return False
    if a.get("date") != b.get("date") or a.get("sport") != b.get("sport"):
        return False
    if a.get("multisport_parent") != b.get("multisport_parent"):
        return False

    start_delta = _start_delta_minutes(a, b)
    if start_delta is not None and start_delta > 15:
        return False
    if start_delta is None:
        normalize = lambda value: _re.sub(r"\W+", "", str(value or "").lower())
        if normalize(a.get("name")) != normalize(b.get("name")):
            return False

    duration_a, duration_b = float(a.get("minutes") or 0), float(b.get("minutes") or 0)
    if max(duration_a, duration_b) <= 0:
        return False
    if abs(duration_a - duration_b) > max(2.0, 0.06 * max(duration_a, duration_b)):
        return False

    comparable = 1  # duration
    km_a, km_b = a.get("km"), b.get("km")
    if isinstance(km_a, (int, float)) and isinstance(km_b, (int, float)):
        comparable += 1
        if abs(km_a - km_b) > max(0.3, 0.04 * max(km_a, km_b, 1)):
            return False
    hr_a, hr_b = a.get("hr_avg"), b.get("hr_avg")
    if isinstance(hr_a, (int, float)) and isinstance(hr_b, (int, float)):
        comparable += 1
        if abs(hr_a - hr_b) > 3:
            return False
    max_a, max_b = a.get("hr_max"), b.get("hr_max")
    if isinstance(max_a, (int, float)) and isinstance(max_b, (int, float)):
        comparable += 1
        if abs(max_a - max_b) > 4:
            return False
    return comparable >= 2 and (start_delta is not None or comparable >= 3)


def _dedupe_synced_activities(activities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse confidently duplicated provider rows and retain an audit marker."""
    unique: list[dict[str, Any]] = []
    for activity in activities:
        existing = next((row for row in unique if _same_synced_session(row, activity)), None)
        if existing is None:
            unique.append(activity)
            continue
        existing["deduplicated_sync_count"] = int(existing.get("deduplicated_sync_count") or 1) + 1
        ids = existing.setdefault("deduplicated_activity_ids", [existing.get("activity_id")])
        if activity.get("activity_id") not in ids:
            ids.append(activity.get("activity_id"))
        names = existing.setdefault("deduplicated_names", [existing.get("name")])
        if activity.get("name") and activity.get("name") not in names:
            names.append(activity.get("name"))
        # Keep the richer copy without ever adding the duplicated load/volume.
        for key in ("km", "hr_avg", "hr_max", "load", "avg_power_w", "norm_power_w",
                    "pace_min_km", "start_local", "activity_end_local"):
            if existing.get(key) is None and activity.get(key) is not None:
                existing[key] = activity[key]
    return unique


def _activity_end_local(start_local: Any, duration_seconds: Any) -> str | None:
    start = _as_local_datetime(start_local)
    if start is None or not isinstance(duration_seconds, (int, float)) or duration_seconds < 0:
        return None
    return (start + datetime.timedelta(seconds=float(duration_seconds))).isoformat(timespec="seconds")


def _activity_revision(activities: list[dict[str, Any]]) -> str:
    """Stable fingerprint of the returned activity set, excluding fetch time."""
    import hashlib
    import json
    rows = sorted((
        str(a.get("activity_id") or a.get("manual_id") or ""),
        str(a.get("date") or ""),
        str(a.get("start_local") or ""),
        str(a.get("sport") or ""),
        str(a.get("minutes") or ""),
        str(a.get("km") or ""),
        str(a.get("load") or ""),
    ) for a in activities)
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()[:20]


def _latest_garmin_activity(activities: list[dict[str, Any]], fetched_at: str) -> dict[str, Any] | None:
    rows = [a for a in activities if a.get("provider") == "Garmin" and a.get("date")]
    if not rows:
        return None
    latest = max(rows, key=lambda a: (
        _as_local_datetime(a.get("activity_end_local") or a.get("start_local"))
        or datetime.datetime.min.replace(tzinfo=config.local_now().tzinfo),
        str(a.get("activity_id") or ""),
    ))
    return {
        "activity_id": latest.get("activity_id"),
        "date": latest.get("date"),
        "start_local": latest.get("start_local"),
        "end_local": latest.get("activity_end_local"),
        "sport": latest.get("sport"),
        "observed_at": fetched_at,
        "source": "measured",
        "provider": "Garmin",
    }


def _provider_of(raw: Any) -> str:
    """Who recorded a raw activity row: Strava rows are tagged, the rest are Garmin's."""
    return "Strava" if isinstance(raw, dict) and raw.get("_tc_provider") == "Strava" else "Garmin"


class GarminReadError(RuntimeError):
    """Garmin did not answer a read, and there is no earlier answer to stand in."""


# The newest-first page every recent-activity read shares.
_ACTIVITY_PAGE = 100
# The last activity list Garmin did answer with, kept for as long as the process
# lives. A failed pull is not an empty week: it shows this, marked stale.
_LAST_ACTIVITIES: dict[str, Any] = {"client": None, "rows": None, "fetched_at": None}


def _with_strava(garmin_rows: list[Any], days: int, *, page_full: bool) -> list[Any]:
    """Garmin's rows plus Strava sessions Garmin does not have. Garmin wins duplicates.

    When the Garmin page is full (it stopped at its row limit), Strava rows older
    than the page's oldest day are left out, since Garmin may well have them on
    a page that was not read.
    """
    from . import strava_source
    if not strava_source.enabled():
        return garmin_rows
    strava = strava_source.raw_activities(days)
    if not strava:
        return garmin_rows
    not_before = None
    if page_full:
        days_seen = [d for d in (_activity_day(a) for a in garmin_rows if isinstance(a, dict)) if d]
        not_before = min(days_seen) if days_seen else None
    return strava_source.merge(garmin_rows, strava, not_before=not_before)


def _newest_activities(c: Any, days: int = 14
                       ) -> tuple[list[Any], dict[str, Any] | None, str | None]:
    """The newest activity page, or the last good one with a note saying it is stale.

    Sessions only Strava has (the backup source) are merged in; Garmin wins every
    duplicate. The third value is a note when Garmin did not answer at all and the
    list is Strava's alone.

    Raises `GarminReadError` when Garmin does not answer, nothing was ever read
    and Strava cannot stand in. An empty list is a real answer (no activities)
    and is returned as one.
    """
    try:
        rows = c.get_activities(0, _ACTIVITY_PAGE)
    except Exception as exc:
        held = _LAST_ACTIVITIES
        if held["client"] is c and held["rows"] is not None:
            rows = copy.deepcopy(held["rows"])
            return _with_strava(rows, days, page_full=len(rows) >= _ACTIVITY_PAGE), {
                "since": held["fetched_at"],
                "reason": f"Garmin did not answer ({type(exc).__name__}); showing the last sync",
            }, None
        from . import strava_source
        if strava_source.enabled():
            strava = strava_source.raw_activities(days)
            if strava or not strava_source.status().get("last_error"):
                return strava, None, (f"Garmin did not answer ({type(exc).__name__}); "
                                      "activities are from Strava")
        raise GarminReadError(
            f"Garmin did not answer the activity list ({type(exc).__name__})") from exc
    rows = rows if isinstance(rows, list) else []
    _LAST_ACTIVITIES.update({"client": c, "rows": copy.deepcopy(rows), "fetched_at": _iso_now()})
    return _with_strava(rows, days, page_full=len(rows) >= _ACTIVITY_PAGE), None, None


# Older pages change only when a new activity pushes everything down one place,
# so they are kept until the newest page's ends move.
_HISTORY_PAGE = 300
_HISTORY_MAX_ROWS = 3000
_HISTORY_TTL_S = 6 * 60 * 60
_HISTORY_LOCK = threading.Lock()
_HISTORY: dict[str, Any] = {"client": None, "head": None, "rows": [], "reach": None,
                            "exhausted": False, "mono": 0.0, "wall": 0.0}


def _activity_day(activity: dict[str, Any]) -> str:
    return (activity.get("startTimeLocal") or "")[:10]


def _older_activities(c: Any, first: list[dict[str, Any]], cutoff: str
                      ) -> tuple[list[dict[str, Any]], bool]:
    """Activity rows after the newest page, back to `cutoff`, and whether history ran out."""
    head = (first[0].get("activityId"), first[-1].get("activityId")) if first else None
    with _HISTORY_LOCK:
        held = _HISTORY
        in_window = (0 <= time.monotonic() - held["mono"] < _HISTORY_TTL_S
                     and 0 <= time.time() - held["wall"] < _HISTORY_TTL_S)
        deep_enough = held["exhausted"] or (held["reach"] is not None and held["reach"] < cutoff)
        if held["client"] is c and held["head"] == head and in_window and deep_enough:
            return list(held["rows"]), bool(held["exhausted"])
        rows: list[dict[str, Any]] = []
        exhausted = False
        reach: str | None = None
        start = _ACTIVITY_PAGE
        while len(rows) < _HISTORY_MAX_ROWS:
            page = c.get_activities(start, _HISTORY_PAGE)
            page = [a for a in page if isinstance(a, dict)] if isinstance(page, list) else []
            rows.extend(page)
            days = [d for d in (_activity_day(a) for a in page) if d]
            if days:
                reach = min(days) if reach is None else min(reach, min(days))
            if len(page) < _HISTORY_PAGE:
                exhausted = True
                break
            if reach is not None and reach < cutoff:
                break
            start += _HISTORY_PAGE
        held.update({"client": c, "head": head, "rows": rows, "reach": reach,
                     "exhausted": exhausted, "mono": time.monotonic(), "wall": time.time()})
        return list(rows), exhausted


def activity_history(days: int) -> dict[str, Any]:
    """Raw Garmin activity rows for the last `days` days, newest first.

    Recent-load reads stop at the newest 100 activities, which is about three
    months for this athlete. Anything that needs a longer view (the fitness
    model's warm-up, per-sport trends) reads this instead. The newest page is the
    one every other read shares; older pages are fetched once and kept until a
    new activity arrives. Rows are Garmin's own dicts and must be treated as
    read-only. `complete` is False when the pull stopped before reaching `from`.
    Raises when Garmin does not answer.
    """
    c = get_client()
    cutoff = _days_back(days)
    try:
        raw = c.get_activities(0, _ACTIVITY_PAGE)
    except Exception:
        from . import strava_source
        if not strava_source.enabled():
            raise
        strava = strava_source.raw_activities(days)
        if not strava and strava_source.status().get("last_error"):
            raise
        days_seen = [d for d in (_activity_day(a) for a in strava) if d]
        return {"activities": strava, "from": cutoff,
                "oldest_fetched": min(days_seen) if days_seen else None,
                "complete": True, "garmin_unavailable": True}
    first = [a for a in raw if isinstance(a, dict)] if isinstance(raw, list) else []
    exhausted = len(first) < _ACTIVITY_PAGE
    first_days = [d for d in (_activity_day(a) for a in first) if d]
    older: list[dict[str, Any]] = []
    if not exhausted and (not first_days or min(first_days) >= cutoff):
        older, exhausted = _older_activities(c, first, cutoff)
    rows: list[dict[str, Any]] = []
    seen: set[Any] = set()
    fetched_days: list[str] = []
    for activity in [*first, *older]:
        day = _activity_day(activity)
        if day:
            fetched_days.append(day)
        key = activity.get("activityId")
        if key is not None:
            if key in seen:
                continue
            seen.add(key)
        if day and day >= cutoff:
            rows.append(activity)
    oldest = min(fetched_days) if fetched_days else None
    complete = bool(exhausted or (oldest is not None and oldest < cutoff))
    rows = _with_strava(rows, days, page_full=not complete)
    return {
        "activities": rows,
        "from": cutoff,
        "oldest_fetched": oldest,
        "complete": complete,
    }


def get_recent_load(days: int = 14) -> dict[str, Any]:
    """Recent activities + weekly volume/load by discipline (ramp check).

    When Garmin does not answer, the last list it did answer with is returned
    with `stale: true`, so a failed pull never reads as "no activities". With
    nothing to fall back on this raises `GarminReadError`.
    """
    c = get_client()
    raw, stale, garmin_note = _newest_activities(c, days)
    fetched_at = stale["since"] if stale and stale.get("since") else _iso_now()
    cutoff = _days_back(days)
    acts: list[dict[str, Any]] = []
    for a in raw:
        if not isinstance(a, dict):
            continue
        start = (a.get("startTimeLocal") or "")[:10]
        if start < cutoff:
            continue
        tk = (a.get("activityType") or {}).get("typeKey")
        sport = _bucket(tk, a.get("activityName"))
        entry = {
            "date": start,
            "start_local": a.get("startTimeLocal"),
            "activity_end_local": _activity_end_local(
                a.get("startTimeLocal"), a.get("elapsedDuration") or a.get("duration")
            ),
            "name": a.get("activityName"),
            "sport": sport,
            "type_key": tk,
            "km": round((a.get("distance") or 0) / 1000, 2) if a.get("distance") else None,
            "minutes": round((a.get("duration") or 0) / 60, 1),
            "hr_avg": int(a["averageHR"]) if isinstance(a.get("averageHR"), (int, float)) else None,
            "hr_max": int(a["maxHR"]) if isinstance(a.get("maxHR"), (int, float)) else None,
            "load": a.get("activityTrainingLoad"),
            "activity_id": a.get("activityId"),
            "source": "measured", "provider": _provider_of(a),
        }
        # Sport-specific detail so the coach can grade the session vs its target.
        if sport == "run":
            spd = a.get("averageSpeed")
            if isinstance(spd, (int, float)) and spd > 0:
                sec = 1000.0 / spd
                entry["pace_min_km"] = f"{int(sec // 60)}:{int(sec % 60):02d}"
        if sport == "bike":
            pw = a.get("avgPower") or a.get("averagePower")
            if isinstance(pw, (int, float)):
                entry["avg_power_w"] = int(pw)
            npw = a.get("normPower") or a.get("normalizedPower")
            if isinstance(npw, (int, float)):
                entry["norm_power_w"] = int(npw)
        # Multisport (brick): don't record it as one "other" blob — break it into
        # its individual legs (bike, run, transition), each a first-class row with
        # its own sport, HR, distance and drill-down id, so volume-by-sport and the
        # coach both see the real segments.
        if "multi" in (tk or "").lower():
            legs = _multisport_legs(c, entry["activity_id"])
            if legs:
                pname = a.get("activityName") or "Multisport"
                for i, l in enumerate(legs, 1):
                    # reclassified ride/run-through → label by its real sport
                    if "transition" in (l.get("type_key") or "") and not l.get("ride_through"):
                        label = "transition"
                    elif l.get("ride_through"):
                        label = f"{l['sport']} (ride-through)"
                    else:
                        label = l["sport"]
                    leg_entry = {
                        "date": start, "start_local": a.get("startTimeLocal"),
                        # Child summaries do not always carry independent local
                        # starts. The parent end is still sufficient to prove
                        # that a pre-race/pre-workout metric has been superseded.
                        "activity_end_local": entry.get("activity_end_local"),
                        "name": f"{pname} · {label}",
                        "sport": l["sport"], "type_key": l["type_key"],
                        "km": l["km"], "minutes": l["minutes"],
                        "hr_avg": l["hr_avg"], "hr_max": l["hr_max"],
                        "load": None, "activity_id": l.get("activity_id"),
                        "multisport_parent": entry["activity_id"], "leg": i, "leg_label": label,
                        "source": "measured", "provider": "Garmin",
                    }
                    if l.get("avg_power_w"):
                        leg_entry["avg_power_w"] = l["avg_power_w"]
                    if l.get("pace_min_km"):
                        leg_entry["pace_min_km"] = l["pace_min_km"]
                    acts.append(leg_entry)
                continue  # skip the parent "other" row
        acts.append(entry)

    acts = _dedupe_synced_activities(acts)

    # Merge coach/manually-logged activities (e.g. "I biked this morning" before the
    # watch has synced). Dedup: if Garmin already has that sport on that day, assume
    # it's the same session and drop the manual one to avoid double-counting.
    try:
        from . import db
        garmin_keys = {(a["date"], a["sport"]) for a in acts}
        for m in db.get_manual_activities(cutoff, _today()):
            if (m["date"], m["sport"]) in garmin_keys:
                continue
            # A logged stretch/yoga is mobility, not the sport it was filed under.
            msport = "mobility" if _is_mobility(m.get("name"), m["sport"]) else m["sport"]
            acts.append({
                "date": m["date"], "name": m.get("name") or f"{m['sport']} (logged)",
                "sport": msport, "type_key": m["sport"],
                "km": m.get("km"), "minutes": m.get("minutes") or 0,
                "hr_avg": m.get("hr_avg"), "hr_max": None, "load": None,
                "activity_id": None, "manual": True, "manual_id": m["id"],
                "activity_end_local": None,
                "notes": m.get("notes"),
                "source": "self-reported", "provider": None,
            })
    except Exception:
        pass

    acts.sort(key=lambda x: x["date"], reverse=True)

    by_sport: dict[str, Any] = {}
    for a in acts:
        b = by_sport.setdefault(a["sport"], {"sessions": 0, "km": 0.0, "hours": 0.0, "load": 0.0})
        b["sessions"] += 1
        b["km"] += a["km"] or 0
        b["hours"] += a["minutes"] / 60
        b["load"] += a["load"] or 0
    for b in by_sport.values():
        b["km"] = round(b["km"], 1)
        b["hours"] = round(b["hours"], 1)
        b["load"] = round(b["load"], 0)

    payload = {
        "period_days": days,
        "count": len(acts),
        "by_sport": by_sport,
        "activities": acts,
        "fetched_at": fetched_at,
        "source": "measured and self-reported where tagged per activity",
        "activity_revision": _activity_revision(acts),
        "latest_garmin_activity": _latest_garmin_activity(acts, fetched_at),
    }
    providers = sorted({str(a["provider"]) for a in acts if a.get("provider")})
    payload["providers"] = providers
    if garmin_note:
        payload["garmin_unavailable"] = garmin_note
    if stale:
        payload.update({"stale": True, "stale_since": stale.get("since"),
                        "stale_reason": stale.get("reason")})
    return payload


def _check_metric_after_activity(metric: dict[str, Any], latest: dict[str, Any] | None,
                                 *, expected_date: str) -> None:
    """Downgrade a same-day metric when a newer Garmin activity supersedes it."""
    freshness = metric.get("freshness") if isinstance(metric, dict) else None
    if not isinstance(freshness, dict) or not latest:
        return
    source_date = freshness.get("source_date")
    activity_date = latest.get("date")
    if source_date and activity_date and str(source_date) < str(activity_date):
        freshness.update({
            "state": "stale", "is_current": False,
            "reason": f"A newer Garmin activity exists on {activity_date}",
            "superseded_by_activity": latest,
        })
        return
    if source_date != expected_date or activity_date != expected_date:
        return
    metric_dt = _as_local_datetime(freshness.get("source_timestamp"))
    activity_dt = _as_local_datetime(latest.get("end_local") or latest.get("start_local"))
    if activity_dt is None:
        return
    if metric_dt is None:
        freshness.update({
            "state": "unknown", "is_current": False,
            "reason": "A same-day Garmin activity exists but this metric has no timestamp to verify it includes that activity",
            "superseded_by_activity": latest,
        })
    elif metric_dt < activity_dt:
        freshness.update({
            "state": "stale", "is_current": False,
            "reason": "The Garmin metric predates the latest synced activity",
            "superseded_by_activity": latest,
        })


def reconcile_freshness(readiness: dict[str, Any] | None,
                        training_load: dict[str, Any] | None,
                        recent_load: dict[str, Any] | None
                        ) -> tuple[dict[str, Any], dict[str, Any]]:
    """Cross-check live-looking metrics against the newest synced activity.

    Morning readiness deliberately stays valid as the dated wake-up baseline.
    Only the latest/current readiness snapshot and load metrics are downgraded
    when a later workout means Garmin has not recalculated them yet.
    """
    rd = copy.deepcopy(readiness) if isinstance(readiness, dict) else {}
    tl = copy.deepcopy(training_load) if isinstance(training_load, dict) else {}
    load = recent_load if isinstance(recent_load, dict) else {}
    latest = load.get("latest_garmin_activity")
    if not isinstance(latest, dict):
        latest = _latest_garmin_activity(load.get("activities") or [], load.get("fetched_at") or _iso_now())
    today = _today()
    _check_metric_after_activity(rd.get("current_readiness") or {}, latest, expected_date=today)
    _check_metric_after_activity({"freshness": tl.get("freshness")}, latest, expected_date=today)
    _check_metric_after_activity({"freshness": tl.get("load_focus_freshness")}, latest,
                                 expected_date=today)
    check = {
        "checked_at": _iso_now(),
        "latest_garmin_activity": latest,
        "policy": (
            "Morning readiness remains the wake-up baseline; current readiness and training "
            "load must not predate the latest synced Garmin activity."
        ),
    }
    rd["freshness_check"] = check
    tl["freshness_check"] = check
    return rd, tl


def current_training_load(training_load: dict[str, Any] | None) -> dict[str, Any]:
    """Return only load fields verified current enough for coaching decisions."""
    out = copy.deepcopy(training_load) if isinstance(training_load, dict) else {}
    if (out.get("freshness") or {}).get("is_current") is not True:
        for key in ("acute_load", "chronic_load", "load_ratio", "acwr_status"):
            out[key] = None
    if (out.get("load_focus_freshness") or {}).get("is_current") is not True:
        out["load_focus"] = None
    return out


def _kcal(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return int(round(value))


def get_daily_energy(days: int = 7) -> dict[str, Any]:
    """Garmin's own daily calorie burn: total = resting (BMR) + active.

    Read from the daily summary and never estimated. Today is a running total,
    so it is reported apart from the finished days and left out of the average.
    A day Garmin has no total for is listed as missing, not filled in.
    """
    c = get_client()
    today = config.local_today()
    dates = [(today - datetime.timedelta(days=n)).isoformat() for n in range(days + 1)]
    with ThreadPoolExecutor(max_workers=min(8, len(dates))) as ex:
        rows = list(ex.map(lambda d: _safe(lambda: c.get_user_summary(d)), dates))

    def one(date: str, row: Any) -> dict[str, Any] | None:
        total = _kcal(row.get("totalKilocalories")) if isinstance(row, dict) else None
        if total is None:
            return None
        return {"date": date, "total_kcal": total,
                "active_kcal": _kcal(row.get("activeKilocalories")),
                "resting_kcal": _kcal(row.get("bmrKilocalories"))}

    parsed = [one(d, r) for d, r in zip(dates, rows)]
    now = parsed[0]
    full = [d for d in parsed[1:] if d]

    def mean(key: str) -> int | None:
        vals = [d[key] for d in full if d[key] is not None]
        return int(round(sum(vals) / len(vals))) if vals else None

    return {
        "source": "Garmin daily summary",
        "days": full,
        "average": ({"days": len(full), "total_kcal": mean("total_kcal"),
                     "active_kcal": mean("active_kcal"), "resting_kcal": mean("resting_kcal")}
                    if full else None),
        "today": ({**now, "partial": True,
                   "note": "Running total so far today, not a full day"} if now else None),
        "missing_dates": [d for d, row in zip(dates[1:], parsed[1:]) if row is None],
        "fetched_at": _iso_now(),
    }
