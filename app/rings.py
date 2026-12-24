"""Sleep, recovery, day strain, this week's training, and readiness for the goal.

Sleep and recovery come straight from Garmin (never fabricated; null when
missing). Goal readiness always follows the persisted active event: a profile
switch changes the event inputs, never which hidden scoring system runs.

``get_rings`` is what Today draws from. Each block is built on its own, so one
failed Garmin read leaves a null in that block instead of blanking the screen.
The last payload is kept briefly so a sheet opened from a ring shows the same
numbers the ring did.
"""
from __future__ import annotations

import datetime
import threading
import time
from typing import Any

from . import baselines, config
from . import event_readiness as _event_readiness, garmin_source


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


# A day worth this many average days of training load fills the load part of
# the strain score.
STRAIN_FULL_DAY_MULTIPLE = 3.0
# Garmin's chronic load when it has none to give (a week-scale number).
DEFAULT_CHRONIC_LOAD = 450.0


def daily_average_load(chronic_load: float | None) -> float:
    """Average training load per day.

    Garmin's chronic load is on the same scale as its 7-day acute load (their
    quotient is the load ratio), so it is a week's worth, not a day's.
    """
    chronic = chronic_load if isinstance(chronic_load, (int, float)) and chronic_load else None
    return max(chronic or DEFAULT_CHRONIC_LOAD, 100.0) / 7.0


def day_strain(client: Any, today: str, chronic_load: float | None) -> dict[str, Any]:
    """0–100 strain from today's training load (vs the daily average load),
    intensity minutes, steps, and active calories."""
    stats = _safe(lambda: client.get_stats(today)) or {}
    acts = _safe(lambda: client.get_activities(0, 30)) or []
    today_load = sum((a.get("activityTrainingLoad") or 0) for a in acts
                     if (a.get("startTimeLocal") or "")[:10] == today)
    n_acts = sum(1 for a in acts if (a.get("startTimeLocal") or "")[:10] == today
                 and (a.get("activityTrainingLoad") or 0) > 0)

    vig = stats.get("vigorousIntensityMinutes") or 0
    mod = stats.get("moderateIntensityMinutes") or 0
    steps = stats.get("totalSteps") or 0
    step_goal = stats.get("dailyStepGoal") or 10000
    active_kcal = stats.get("activeKilocalories") or 0
    floors = stats.get("floorsAscended") or 0

    # components (each 0..1)
    daily = daily_average_load(chronic_load)
    load_c = min(1.0, (today_load / daily) / STRAIN_FULL_DAY_MULTIPLE)
    im_c = min(1.0, (vig * 2 + mod) / 90)
    steps_c = min(1.0, steps / max(step_goal, 1))
    kcal_c = min(1.0, active_kcal / 700)

    strain = round(100 * (0.55 * load_c + 0.20 * im_c + 0.10 * steps_c + 0.15 * kcal_c))
    label = ("All out" if strain >= 85 else "Hard" if strain >= 65 else
             "Moderate" if strain >= 40 else "Light" if strain >= 15 else "Resting")
    return {
        "score": strain, "label": label,
        "inputs": {"training_load_today": round(today_load), "activities": n_acts,
                   "intensity_min": vig * 2 + mod, "steps": steps,
                   "step_goal": step_goal, "daily_average_load": round(daily),
                   "active_kcal": round(active_kcal), "floors": round(floors, 1)},
    }


def t100_readiness(load14: dict[str, Any], training_load: dict[str, Any],
                   readiness_score: float | None, days_left: int) -> dict[str, Any]:
    """Legacy API alias for older callers.

    It deliberately does not select a T100 formula. Even an older client gets
    readiness for the currently persisted event profile.
    """
    long_load = _safe(lambda: garmin_source.get_recent_load(
        _event_readiness.LONG_RUN_WINDOW_DAYS)) or {}
    return _event_readiness.readiness(
        load14=load14, training_load=training_load,
        readiness_score=readiness_score, days_left=days_left,
        profile=config.active_event_profile(),
        activities=long_load.get("activities"),
    )


# ---------------------------------------------------------------------- sleep

def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _hours_to_min(value: Any) -> int | None:
    hours = _num(value)
    return round(hours * 60) if hours is not None and hours >= 0 else None


def _clock(stamp: Any) -> str | None:
    """``HH:MM`` out of a local ISO stamp."""
    text = str(stamp or "")
    return text[11:16] if len(text) >= 16 and text[13] == ":" else None


def _duration_label(minutes: int | None) -> str:
    if not minutes:
        return "—"
    return f"{minutes // 60} h {minutes % 60:02d}"


def stage_timeline(stages: Any) -> list[dict[str, Any]]:
    """Garmin's stage blocks as chart segments: stage, local start, length and
    minutes since the first block. Empty when Garmin sent no timeline."""
    if not isinstance(stages, list):
        return []
    rows = [b for b in stages if isinstance(b, dict) and b.get("stage") and b.get("start")
            and _num(b.get("minutes"))]
    rows.sort(key=lambda b: str(b["start"]))
    out: list[dict[str, Any]] = []
    offset = 0.0
    for block in rows:
        minutes = float(block["minutes"])
        out.append({"stage": str(block["stage"]), "start": _clock(block["start"]),
                    "minutes": round(minutes), "offset_min": round(offset)})
        offset += minutes
    return out


def sleep_block(summary: Any) -> dict[str, Any]:
    """The Sleep ring, chip and sheet numbers from ``get_readiness()["sleep"]``.

    Pure. Durations are whole minutes, clock times are local ``HH:MM``. A field
    Garmin did not send is null; nothing is filled in.
    """
    summary = summary if isinstance(summary, dict) else {}
    duration = _hours_to_min(summary.get("hours")) or None
    need = _hours_to_min(summary.get("need_h")) or None
    pct = _num(summary.get("pct_of_need"))
    if pct is None and duration and need:
        pct = round(100 * duration / need)
    in_bed = _hours_to_min(summary.get("time_in_bed_h")) or None
    efficiency = _num(summary.get("efficiency_pct"))
    wake_ups = _num(summary.get("awakenings"))
    timeline = stage_timeline(summary.get("stages"))
    return {
        "score": _num(summary.get("score")),
        "label": _duration_label(duration),
        "duration_min": duration,
        "hours": round(duration / 60, 2) if duration else None,
        "need_min": need,
        "pct_of_need": round(pct) if pct is not None else None,
        "bedtime": _clock(summary.get("bedtime")),
        "wake_time": _clock(summary.get("wake_time")),
        "bedtime_local": summary.get("bedtime"),
        "wake_local": summary.get("wake_time"),
        "in_bed_min": in_bed,
        "efficiency_pct": round(efficiency) if efficiency is not None else None,
        "wake_ups": int(wake_ups) if wake_ups is not None else None,
        "stages_min": {"deep": _hours_to_min(summary.get("deep_h")),
                       "rem": _hours_to_min(summary.get("rem_h")),
                       "light": _hours_to_min(summary.get("light_h")),
                       "awake": _hours_to_min(summary.get("awake_h"))},
        "has_timeline": bool(timeline),
        "stage_timeline": timeline,
        "avg_overnight_hrv_ms": _num(summary.get("avg_overnight_hrv_ms")),
    }


def _clock_minus(clock: str | None, minutes: Any) -> str | None:
    """``HH:MM`` moved back by `minutes`, wrapping past midnight."""
    if not clock or not isinstance(minutes, (int, float)) or isinstance(minutes, bool):
        return None
    try:
        hour, minute = int(clock[:2]), int(clock[3:5])
    except ValueError:
        return None
    total = (hour * 60 + minute - int(round(minutes))) % (24 * 60)
    return f"{total // 60:02d}:{total % 60:02d}"


WIND_DOWN_MIN = 30


def wind_down(block: Any) -> dict[str, Any] | None:
    """When to start winding down tonight.

    Worked out from two measured values: Garmin's sleep need and this
    morning's wake time. It assumes tomorrow's alarm matches today's, and says
    so. ``None`` when either value is missing.
    """
    block = block if isinstance(block, dict) else {}
    need, wake = block.get("need_min"), block.get("wake_time")
    lights_out = _clock_minus(wake, need)
    start = _clock_minus(lights_out, WIND_DOWN_MIN)
    if not lights_out or not start:
        return None
    return {
        "start": start, "lights_out": lights_out, "wake_time": wake, "need_min": need,
        "sentence": (f"Start winding down at {start} for lights out by {lights_out}. "
                     f"That covers {_duration_label(need)} of sleep before a {wake} wake."),
        "basis": "Garmin's sleep need, counted back from this morning's wake time.",
    }


_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def hrv_week(points: Any, today: datetime.date, tonight: Any = None) -> list[dict[str, Any]]:
    """Seven nights of HRV for the trend line, oldest first, today last.

    ``points`` is ``get_readiness()["hrv"]["series_7d"]`` (``date`` and
    ``hrv_ms``). A night with no reading stays null; nothing is filled in.
    Pure.
    """
    known: dict[str, Any] = {}
    for point in points if isinstance(points, list) else []:
        if isinstance(point, dict) and point.get("date"):
            value = point.get("hrv_ms", point.get("value"))
            known[str(point["date"])[:10]] = _num(value)
    tonight = _num(tonight)
    if tonight is not None:
        known[today.isoformat()] = tonight
    out = []
    for back in range(6, -1, -1):
        day = today - datetime.timedelta(days=back)
        out.append({"date": day.isoformat(), "label": _WEEKDAYS[day.weekday()],
                    "value": known.get(day.isoformat())})
    return out


def readiness_sentence(signal: Any) -> str:
    """One plain line on what to do today, from the app's single readiness call."""
    signal = signal if isinstance(signal, dict) else {}
    level = signal.get("level")
    reason = str(signal.get("reason") or "").replace("; ", ", ")
    if level == "good":
        return "Recovered. Do today's session as planned."
    if level == "moderate":
        return f"A little run down ({reason}). Do the session and add nothing extra."
    if level == "poor":
        return f"Run down ({reason}). Keep today easy."
    return "No current readiness score from Garmin. Go by feel today."


# ------------------------------------------------------------------ snapshot

_SNAPSHOT_MAX_AGE_S = 300
_snapshot_lock = threading.Lock()
_snapshot: dict[str, Any] = {"ts": 0.0, "date": None, "profile": None, "payload": None}


def clear_cache() -> None:
    with _snapshot_lock:
        _snapshot.update({"ts": 0.0, "date": None, "profile": None, "payload": None})


def _profile_id() -> str:
    return str((_safe(config.active_event_profile) or {}).get("id") or "")


def cached_block(name: str, max_age_s: float = _SNAPSHOT_MAX_AGE_S) -> Any:
    """One block of the payload Today last drew, or ``None`` if it is too old.

    Sheets use this so the number in the sheet is the number on the ring.
    """
    today = config.local_today().isoformat()
    with _snapshot_lock:
        payload = _snapshot["payload"]
        if (payload is None or _snapshot["date"] != today
                or _snapshot["profile"] != _profile_id()
                or time.time() - _snapshot["ts"] >= max_age_s):
            return None
        return payload.get(name)


def decision_inputs() -> dict[str, Any]:
    """The freshness-checked inputs the rings score from.

    The ring and its sheet both go through here, so a load figure Garmin has
    not recalculated since the last workout is dropped in both places.
    """
    readiness = _safe(garmin_source.get_readiness) or {}
    tl = _safe(garmin_source.get_training_load) or {}
    # One six-week activity read feeds the freshness check, this week's
    # training, the long sessions and plan adherence.
    load42 = _safe(lambda: garmin_source.get_recent_load(
        _event_readiness.LONG_RUN_WINDOW_DAYS)) or {}
    readiness, tl = garmin_source.reconcile_freshness(readiness, tl, load42)
    morning = readiness.get("training_readiness") or {}
    return {
        "readiness": readiness,
        "training_load": tl,
        "decision_training_load": garmin_source.current_training_load(tl),
        "load42": load42,
        "readiness_score": (morning.get("score")
                            if (morning.get("freshness") or {}).get("is_current") is True
                            else None),
    }


def event_ready_now(inputs: dict[str, Any] | None = None) -> dict[str, Any]:
    """Readiness for the active event, from the same inputs the ring uses."""
    inputs = inputs or decision_inputs()
    return _event_readiness.live(
        load42=inputs["load42"], training_load=inputs["decision_training_load"],
        readiness_score=inputs["readiness_score"])


def _wellness_baseline(column: str, today: str) -> float | None:
    """The athlete's own recent average for a daily marker (needs five days)."""
    from . import db
    rows = _safe(lambda: db.get_wellness(60)) or []
    past = [row[column] for row in rows
            if isinstance(row.get(column), (int, float)) and row.get("date") != today]
    return round(sum(past) / len(past), 1) if len(past) >= 5 else None


def training_week(load42: Any, today: datetime.date) -> dict[str, Any] | None:
    """This week's planned against done, for the Training ring and chip."""
    from . import compliance
    week = compliance.week_view(None, today, load=load42 if isinstance(load42, dict) else None)
    if not isinstance(week, dict) or week.get("error"):
        return None
    minutes, sessions = week["minutes"], week["sessions"]
    planned = sessions["planned"]
    return {
        "week_start": week["week_start"],
        "minutes_done": minutes["done"],
        "minutes_planned": minutes["planned"],
        "pct": minutes["pct"],
        "sessions_done": sessions["done"],
        "sessions_planned": planned,
        "sessions_missed": sessions["missed"],
        "label": (f"{sessions['done']} of {planned} sessions this week" if planned
                  else "No sessions planned this week"),
        "has_plan": week["has_plan"],
        "activities_ok": week["activities_ok"],
    }


def get_rings() -> dict[str, Any]:
    c = _safe(garmin_source.get_client)
    today_date = config.local_today()
    today = today_date.isoformat()

    inputs = decision_inputs()
    readiness = inputs["readiness"]
    decision_tl = inputs["decision_training_load"]
    load42 = inputs["load42"]
    tr_score = inputs["readiness_score"]

    tr = readiness.get("training_readiness") or {}       # morning recovery (stable)
    cur = readiness.get("current_readiness") or {}        # latest Garmin intraday snapshot
    cur_is_current = (cur.get("freshness") or {}).get("is_current") is True
    hrv = readiness.get("hrv") or {}
    sleep_payload = sleep_block(readiness.get("sleep"))
    sleep_payload["wind_down"] = wind_down(sleep_payload)

    from . import suggest
    signal = _safe(lambda: suggest._readiness_signal(readiness)) or {
        "level": "unknown", "reason": "readiness data unavailable", "downregulate": False}
    hrv_ms = hrv.get("last_night_ms")
    if hrv_ms is None:
        hrv_ms = sleep_payload["avg_overnight_hrv_ms"]

    payload = {
        "date": today,
        "sleep": sleep_payload,
        # "Recovery" = morning post-sleep readiness; a verified-current intraday
        # snapshot may be shown underneath without replacing the morning score.
        "readiness": {"score": tr_score, "label": (tr.get("level") or "—").title(),
                      "freshness": tr.get("freshness"),
                      "current": cur.get("score") if cur_is_current else None,
                      "current_last_known": cur.get("score"),
                      "current_label": (cur.get("level") or "").title(),
                      "current_post_exercise": bool(cur.get("is_post_exercise") and cur_is_current),
                      "current_freshness": cur.get("freshness"),
                      "hrv_ms": hrv_ms,
                      "hrv_weekly_ms": hrv.get("weekly_ms"),
                      "hrv_baseline_ms": _wellness_baseline("hrv_ms", today),
                      "hrv_baseline_low_ms": hrv.get("baseline_low_ms"),
                      "hrv_baseline_high_ms": hrv.get("baseline_high_ms"),
                      "hrv_status": hrv.get("status"),
                      "hrv_7d": hrv_week(hrv.get("series_7d"), today_date, hrv_ms),
                      "resting_hr_bpm": readiness.get("resting_hr_bpm"),
                      "resting_hr_baseline_bpm": _wellness_baseline("rhr_bpm", today),
                      # The one readiness verdict, shared with today's session tile.
                      "signal": {"level": signal.get("level"), "reason": signal.get("reason"),
                                 "downregulate": bool(signal.get("downregulate"))},
                      "sentence": readiness_sentence(signal)},
        # Today's markers against the last 28 days, for the bars on Today.
        "ranges": _safe(baselines.recent_ranges),
        "strain": day_strain(c, today, decision_tl.get("chronic_load")),
        "training": _safe(lambda: training_week(load42, today_date)),
        # One readiness ring follows the persisted active event.
        "event_ready": event_ready_now(inputs),
    }

    with _snapshot_lock:
        _snapshot.update({"ts": time.time(), "date": today, "profile": _profile_id(),
                          "payload": payload})
    return payload
