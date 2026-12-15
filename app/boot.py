"""Everything the Today screen needs, in one answer that never makes it wait.

Opening the app used to cost eleven requests, four of which each pulled the
same readiness record from Garmin. `bundle()` builds the lot once, concurrently,
and keeps the result in two places: in memory for a minute, and in SQLite for
as long as it takes.

That second copy is the point. A machine that has just been started has nothing
in memory and Garmin takes seconds to answer, so the first reply comes from the
stored copy at once, marked `stale` with the time it was built (`as_of`), while
a background thread fetches the real thing. The page paints immediately and
asks again with `wait=1` to swap in the fresh numbers.

Three rules keep a stored copy honest:

- It never crosses a day silently. Recovery belongs to the morning it was
  measured, so a copy from another day has its day-scoped parts withheld
  (`pending`) instead of shown as today's.
- It never crosses an event. The copy is stored under the active event profile.
- A part that failed to refresh keeps its last good value from the same day and
  is listed in `errors`; one slow Garmin read cannot blank the screen.

Parts that are read from the local database (race countdown, the plan window,
the greeting name) are never stored: they are rebuilt on every answer, and none
of them may wait on a network. The connection report can (it checks the Hevy
key), so it is built with the Garmin parts and stored with them.
"""
from __future__ import annotations

import datetime
import json
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable

from . import (baselines, coach, coaching_contract, config, db, fitness_trend,
               garmin_source, insights, nudges, rings, suggest)

# A bundle younger than this is served as it is.
FRESH_S = 60
# A bundle in which some part failed to refresh is retried sooner.
ERROR_RETRY_S = 10
# A refresh still running after this long is given up on and a new one may start.
FLIGHT_MAX_S = 120
# How long `wait=1` holds the request for a refresh that is under way.
WAIT_S = 25
SNAPSHOT_KEY = "boot_snapshot_v1"
PLAN_DAYS_AHEAD = 14

# Built from Garmin and stored. Order is the order they appear in the answer.
SNAPSHOT_PARTS = ("readiness", "load", "suggestion", "rings", "training_load",
                  "fitness", "fitness_age", "pmc", "insights", "nudges", "compliance",
                  "health")
# Rebuilt from the local database on every answer. Nothing here touches a network.
LIVE_PARTS = ("race", "athlete", "plan")
# Only true for the day they were built on.
DAY_SCOPED = frozenset({"readiness", "rings", "training_load", "insights", "nudges"})
# Slow-moving records. If one fails to refresh, the last good value stands in
# even when it was read on an earlier day; `part_as_of` says when.
CARRY_ACROSS_DAYS = frozenset({"fitness", "fitness_age", "pmc"})

# Set by `main` so this module does not import it back.
hooks: dict[str, Callable[..., Any] | None] = {
    "observe_load": None,     # called with the 14-day load after each build
    "health": None,           # -> the /api/health payload (may check Hevy)
    "compliance": None,       # (load) -> this week's plan adherence, or None
    "shell_version": None,    # -> content hash of the page shell
}

_state_lock = threading.Lock()
_state: dict[str, Any] = {"snapshot": None, "loaded": set()}
_flight_lock = threading.Lock()
_flight: dict[str, Any] = {"current": None}     # {"done": Event, "error": str | None}
_gap_fill: dict[str, Any] = {"date": None}


def _error(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


def _profile() -> str:
    return coaching_contract.event_profile_id()


def _today() -> str:
    return config.local_today().isoformat()


def _now_iso() -> str:
    return config.local_now().isoformat(timespec="seconds")


# --- local parts --------------------------------------------------------------
def plan_payload(start: str | None = None, end: str | None = None) -> dict[str, Any]:
    """The plan for a date window, in the shape `/api/plan` has always returned.

    `first_date` and `last_date` are the ends of the whole plan, so a caller
    that asks for a window still knows how long the block is.
    """
    days = db.get_plan(start, end)
    strength_days = (db.get_plan_strength_range(days[0]["date"], days[-1]["date"])
                     if days else [])
    secondary_sessions = (db.get_plan_secondary_range(days[0]["date"], days[-1]["date"])
                          if days else [])
    by_date: dict[str, list[dict]] = {}
    for session in secondary_sessions:
        by_date.setdefault(session["date"], []).append(session)
    for day in days:
        day["secondary_sessions"] = by_date.get(day["date"], [])
    summary = db.plan_summary()
    return {
        "summary": summary, "days": days, "strength_days": strength_days,
        "secondary_sessions": secondary_sessions,
        "first_date": summary.get("start"), "last_date": summary.get("end"),
    }


def plan_window(today: datetime.date | None = None) -> tuple[str, str]:
    """Monday of last week through two weeks ahead: last week, this week, next 7 days."""
    day = today or config.local_today()
    monday = day - datetime.timedelta(days=day.weekday())
    return ((monday - datetime.timedelta(days=7)).isoformat(),
            (day + datetime.timedelta(days=PLAN_DAYS_AHEAD)).isoformat())


def _live_parts() -> dict[str, Any]:
    def guarded(fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - one part must not take the rest down
            return {"error": _error(exc)}

    def plan() -> dict[str, Any]:
        start, end = plan_window()
        return {**plan_payload(start, end), "window": {"start": start, "end": end}}

    def athlete() -> dict[str, Any]:
        try:
            name = garmin_source.display_name()
        except Exception:  # noqa: BLE001 - greet without a name
            name = None
        return {"display_name": name}

    return {
        "race": guarded(config.race_phase),
        "athlete": athlete(),
        "plan": guarded(plan),
    }


# --- snapshot store -----------------------------------------------------------
def _store_key(profile: str) -> str:
    return f"{SNAPSHOT_KEY}:{profile}"


def _persist(snapshot: dict[str, Any]) -> None:
    kept = {k: snapshot[k] for k in ("profile", "date", "as_of", "parts", "errors", "part_as_of")}
    db.set_meta(_store_key(snapshot["profile"]),
                json.dumps(kept, separators=(",", ":"), default=str))


def _load_persisted(profile: str) -> dict[str, Any] | None:
    raw = db.get_meta(_store_key(profile))
    if not raw:
        return None
    try:
        snapshot = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if (not isinstance(snapshot, dict) or snapshot.get("profile") != profile
            or not isinstance(snapshot.get("parts"), dict) or not snapshot.get("as_of")):
        return None
    snapshot.setdefault("errors", {})
    snapshot.setdefault("part_as_of", {})
    # A stored copy has no in-process age: it is never "fresh", only last known.
    snapshot["mono"] = snapshot["wall"] = None
    return snapshot


def _current(profile: str) -> dict[str, Any] | None:
    """The newest snapshot for this profile: memory first, then the stored copy."""
    with _state_lock:
        snapshot = _state["snapshot"]
        if snapshot is not None and snapshot.get("profile") == profile:
            return snapshot
        first_look = profile not in _state["loaded"]
        _state["loaded"].add(profile)
    if not first_look:
        return None
    try:
        stored = _load_persisted(profile)
    except Exception:  # noqa: BLE001 - an unreadable store is the same as an empty one
        stored = None
    if stored is None:
        return None
    with _state_lock:
        held = _state["snapshot"]
        if held is None or held.get("profile") != profile:
            _state["snapshot"] = stored
        return _state["snapshot"]


def _is_fresh(snapshot: dict[str, Any] | None, today: str) -> bool:
    if not snapshot or snapshot.get("date") != today or snapshot.get("mono") is None:
        return False
    window = ERROR_RETRY_S if snapshot.get("errors") else FRESH_S
    # Both clocks: a suspended machine wakes with a monotonic clock that did not move.
    return (0 <= time.monotonic() - snapshot["mono"] < window
            and 0 <= time.time() - snapshot["wall"] < window)


def mark_stale() -> None:
    """Keep the snapshot as last-known data but stop treating it as fresh."""
    with _state_lock:
        snapshot = _state["snapshot"]
        if snapshot is not None:
            snapshot["mono"] = snapshot["wall"] = None


def reset() -> None:
    """Forget everything held in memory (tests, and an event switch)."""
    with _state_lock:
        _state["snapshot"] = None
        _state["loaded"] = set()
    with _flight_lock:
        _flight["current"] = None
    _gap_fill["date"] = None


# --- building -----------------------------------------------------------------
def _slim_pmc(pmc: Any) -> Any:
    """Today's fitness, fatigue and form without the chart series (Stats asks for that)."""
    if not isinstance(pmc, dict) or pmc.get("error"):
        return pmc
    out = {k: v for k, v in pmc.items() if k != "series"}
    series = pmc.get("series") or []
    out["as_of"] = series[-1]["date"] if series else None
    return out


def _build_parts() -> tuple[dict[str, Any], dict[str, str]]:
    """Every Garmin-backed part, fetched concurrently. A failure lands in `errors`."""
    parts: dict[str, Any] = {}
    errors: dict[str, str] = {}

    def take(name: str, future: Future) -> Any:
        try:
            value = future.result()
        except Exception as exc:  # noqa: BLE001 - isolate the part
            errors[name] = _error(exc)
            return None
        if isinstance(value, dict) and value.get("error") and len(value) <= 3:
            errors[name] = str(value["error"])
        parts[name] = value
        return value

    with ThreadPoolExecutor(max_workers=8, thread_name_prefix="boot") as pool:
        # Stage 1: the raw Garmin reads, all at once.
        f_readiness = pool.submit(garmin_source.get_readiness)
        f_load = pool.submit(garmin_source.get_recent_load, 14)
        f_tl = pool.submit(garmin_source.get_training_load)
        f_fitness = pool.submit(garmin_source.get_fitness_markers)
        f_fitness_age = pool.submit(garmin_source.get_fitness_age)
        f_pmc = pool.submit(fitness_trend.get_pmc, 90)
        health = hooks.get("health")
        f_health = pool.submit(health) if health else None

        raw_readiness = take("readiness", f_readiness)
        load = take("load", f_load)
        raw_tl = take("training_load", f_tl)
        take("fitness", f_fitness)
        take("fitness_age", f_fitness_age)

        readiness, training_load = raw_readiness, raw_tl
        if isinstance(load, dict):
            # Current readiness and load must not predate the newest activity.
            try:
                checked_rd, checked_tl = garmin_source.reconcile_freshness(
                    raw_readiness, raw_tl, load)
                if isinstance(raw_readiness, dict):
                    readiness = parts["readiness"] = checked_rd
                if isinstance(raw_tl, dict):
                    training_load = parts["training_load"] = checked_tl
            except Exception as exc:  # noqa: BLE001
                errors.setdefault("training_load", _error(exc))
        if isinstance(raw_readiness, dict):
            try:
                baselines.record_from_readiness(raw_readiness)
            except Exception:  # noqa: BLE001 - the snapshot is a bonus, not the answer
                pass

        # Stage 2: everything derived from those reads. The shared read cache
        # means none of these asks Garmin for a record stage 1 already has.
        f_suggestion = pool.submit(
            suggest.todays_suggestion,
            readiness if isinstance(readiness, dict) else {"error": "readiness unavailable"},
            load if isinstance(load, dict) else None)
        f_rings = pool.submit(rings.get_rings)
        f_nudges = pool.submit(nudges.get_nudges)
        compliance = hooks.get("compliance")
        f_compliance = pool.submit(compliance, load) if compliance else None

        pmc_full = None
        try:
            pmc_full = f_pmc.result()
            parts["pmc"] = _slim_pmc(pmc_full)
            if isinstance(pmc_full, dict) and pmc_full.get("error"):
                errors["pmc"] = str(pmc_full["error"])
        except Exception as exc:  # noqa: BLE001
            errors["pmc"] = _error(exc)

        take("suggestion", f_suggestion)
        ring_data = take("rings", f_rings)
        take("nudges", f_nudges)
        if f_compliance is not None:
            take("compliance", f_compliance)
        else:
            parts["compliance"] = None
        if f_health is not None:
            take("health", f_health)
        else:
            parts["health"] = None

        # Stage 3: signals read the pieces above instead of fetching them again.
        try:
            parts["insights"] = insights.get_insights(
                pmc_data=pmc_full if isinstance(pmc_full, dict) else {},
                training_load_data=training_load if isinstance(training_load, dict) else {},
                rings_data=ring_data if isinstance(ring_data, dict) else {},
            )
        except Exception as exc:  # noqa: BLE001
            errors["insights"] = _error(exc)

    observe = hooks.get("observe_load")
    if observe and isinstance(load, dict):
        try:
            observe(load)
        except Exception:  # noqa: BLE001
            pass
    try:
        coach.prime_context_cache(
            readiness=readiness if isinstance(readiness, dict) else None,
            fitness=parts.get("fitness") if isinstance(parts.get("fitness"), dict) else None,
            load=load if isinstance(load, dict) else None)
    except Exception:  # noqa: BLE001 - priming Coach is a courtesy
        pass
    return parts, errors


def _build_snapshot(previous: dict[str, Any] | None) -> dict[str, Any]:
    profile, today = _profile(), _today()
    parts, errors = _build_parts()
    as_of = _now_iso()
    part_as_of = {name: as_of for name in parts}
    carry = previous if previous and previous.get("profile") == profile else None
    same_day = bool(carry) and carry.get("date") == today
    for name in SNAPSHOT_PARTS:
        failed = name in errors
        if name in parts and not failed:
            continue
        usable = carry is not None and (same_day or name in CARRY_ACROSS_DAYS)
        old = (carry.get("parts") or {}).get(name) if usable else None
        if old is not None and not (isinstance(old, dict) and old.get("error")):
            # Keep the last good value; `errors` says the refresh failed.
            parts[name] = old
            part_as_of[name] = (carry.get("part_as_of") or {}).get(name) or carry["as_of"]
        elif name not in parts:
            parts[name] = {"error": errors.get(name, "unavailable")}
    return {"profile": profile, "date": today, "as_of": as_of, "parts": parts,
            "errors": errors, "part_as_of": part_as_of,
            "mono": time.monotonic(), "wall": time.time()}


def _fill_wellness_gaps_once_a_day() -> None:
    """Ask Garmin for recovery markers on recent days the app was not opened.

    The 7-day HRV and sleep trends read stored daily snapshots, and a day nobody
    opened the app has none. Runs at most once per local day, after a refresh,
    so it never slows one down.
    """
    today = _today()
    if _gap_fill["date"] == today:
        return
    _gap_fill["date"] = today
    try:
        baselines.backfill(7)
    except Exception:  # noqa: BLE001
        pass


def _refresh_now() -> dict[str, Any]:
    """Build a snapshot, keep it, store it. Raises only if nothing could be built."""
    profile = _profile()
    snapshot = _build_snapshot(_current(profile))
    with _state_lock:
        _state["snapshot"] = snapshot
        _state["loaded"].add(profile)
    try:
        _persist(snapshot)
    except Exception:  # noqa: BLE001 - memory still has it
        pass
    return snapshot


def _fly(flight: dict[str, Any], *, gap_fill: bool) -> None:
    try:
        _refresh_now()
    except Exception as exc:  # noqa: BLE001
        flight["error"] = _error(exc)
    finally:
        flight["done"].set()
    if gap_fill and not flight.get("error"):
        _fill_wellness_gaps_once_a_day()


def refresh_async(*, gap_fill: bool = True) -> threading.Event:
    """Start a background refresh unless one is already running. One at a time."""
    with _flight_lock:
        current = _flight["current"]
        if (current is not None and not current["done"].is_set()
                and 0 <= time.time() - current["started"] < FLIGHT_MAX_S):
            return current["done"]
        flight = {"done": threading.Event(), "error": None, "started": time.time()}
        flight["thread"] = threading.Thread(
            target=_fly, args=(flight,), kwargs={"gap_fill": gap_fill},
            daemon=True, name="boot-refresh")
        _flight["current"] = flight
        flight["thread"].start()
        return flight["done"]


def refreshing() -> bool:
    with _flight_lock:
        current = _flight["current"]
        return current is not None and not current["done"].is_set()


def wait_idle(timeout: float = 10.0) -> bool:
    """Block until the background refresh, and the gap fill after it, has ended.

    For tests and scripts that must not leave a thread running behind them.
    """
    with _flight_lock:
        current = _flight["current"]
    thread = current.get("thread") if current else None
    if thread is None:
        return True
    thread.join(timeout)
    return not thread.is_alive()


def _last_refresh_error() -> str | None:
    with _flight_lock:
        current = _flight["current"]
        return current.get("error") if current else None


# --- answering ----------------------------------------------------------------
def _answer(snapshot: dict[str, Any], *, stale: bool, parts: set[str] | None) -> dict[str, Any]:
    today = _today()
    same_day = snapshot.get("date") == today
    held = dict(snapshot.get("parts") or {})
    pending: list[str] = []
    if stale:
        if not same_day:
            # Yesterday's recovery is not today's. Hold those cards back.
            for name in SNAPSHOT_PARTS:
                if name in DAY_SCOPED and held.get(name) is not None:
                    held[name] = None
                    pending.append(name)
    # Today's session comes from the plan, which is local: work it out again
    # from the stored inputs so a plan edit or a new day shows at once. This
    # holds for a fresh bundle too: a Coach change made a few seconds after the
    # last build must not show the old session for the rest of the minute.
    try:
        readiness = (held.get("readiness") if same_day else None) or {
            "error": f"last synced {snapshot.get('date')}"}
        load = held.get("load") if isinstance(held.get("load"), dict) else {"activities": []}
        held["suggestion"] = suggest.todays_suggestion(readiness, load)
    except Exception:  # noqa: BLE001 - keep the stored one
        pass
    try:
        built = datetime.datetime.fromisoformat(str(snapshot.get("as_of")))
        age_s = max(0, int((config.local_now() - built).total_seconds()))
    except (TypeError, ValueError):
        age_s = None
    shell = hooks.get("shell_version")
    out: dict[str, Any] = {
        "stale": stale,
        "refreshing": refreshing(),
        "as_of": snapshot.get("as_of"),
        "age_s": age_s,
        "date": today,
        "snapshot_date": snapshot.get("date"),
        "same_day": same_day,
        "pending": pending,
        "errors": dict(snapshot.get("errors") or {}),
        "part_as_of": dict(snapshot.get("part_as_of") or {}),
        "shell_version": shell() if shell else None,
    }
    live = _live_parts()
    for name in LIVE_PARTS:
        if parts is None or name in parts:
            out[name] = live.get(name)
    for name in SNAPSHOT_PARTS:
        if parts is None or name in parts:
            out[name] = held.get(name)
    return out


def bundle(*, wait: bool = False, fresh: bool = False,
           parts: set[str] | None = None) -> dict[str, Any]:
    """The Home bundle.

    Default: answer at once. A bundle under a minute old is returned as it is;
    otherwise the last known one is returned with `stale: true` and a refresh
    starts in the background. `wait=True` holds for that refresh (up to
    `WAIT_S`) and returns the fresh bundle. `fresh=True` also drops the shared
    Garmin answers first, for an explicit refresh by the athlete.
    """
    profile, today = _profile(), _today()
    if fresh:
        # A refresh already under way started before the caches were dropped:
        # let it land, then build again from Garmin.
        if refreshing():
            refresh_async().wait(WAIT_S)
        garmin_source.invalidate_read_caches()
        mark_stale()
        wait = True
    snapshot = _current(profile)
    if not fresh and _is_fresh(snapshot, today):
        return _answer(snapshot, stale=False, parts=parts)
    if snapshot is not None and not wait:
        refresh_async()
        return _answer(snapshot, stale=True, parts=parts)
    # Nothing to show yet, or the caller asked to wait: join the refresh.
    done = refresh_async()
    done.wait(WAIT_S)
    latest = _current(profile)
    if latest is None:
        # Never built and the refresh has not landed: say so in the same shape.
        empty = {"profile": profile, "date": today, "as_of": None, "parts": {},
                 "errors": {"boot": _last_refresh_error() or "still loading"},
                 "part_as_of": {}}
        return _answer(empty, stale=True, parts=parts)
    return _answer(latest, stale=not _is_fresh(latest, today), parts=parts)


def warm() -> None:
    """Called once at startup: load the stored copy and start the first refresh."""
    try:
        _current(_profile())
    except Exception:  # noqa: BLE001
        pass
    refresh_async()
