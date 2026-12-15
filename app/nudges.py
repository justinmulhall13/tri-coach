"""Proactive nudges: the coach reaches out instead of waiting to be opened.

Deterministic (no LLM, so they are instant and cheap): reads the plan, readiness,
recent sleep, what has been done and the time of day, then returns a ranked list
of short, actionable pings, for example "Big brick tomorrow. Carb up tonight."
These render in-app and are sent as phone pushes.

Copy rules: plain sentences, no emoji, no dashes. The `icon` field is kept in the
payload for older clients and is always empty.

Nudges also look back. A session that was skipped yesterday, or a week that is
short on swims, is said the next morning instead of being lost at midnight.
"""
from __future__ import annotations

import datetime
from typing import Any

from . import config, db, garmin_source

# A planned session is not "unlogged" until it has had time to finish and sync.
_SYNC_GRACE_MIN = 30
# With no start time on the plan row, fall back to the evening.
_EVENING = (17, 0)
_NIGHTLY = (20, 30)
# Days of activities needed to judge this week (Monday to today) and yesterday.
_LOOKBACK_DAYS = 8


def _is_big(day: dict[str, Any]) -> tuple[bool, str]:
    if not day or day.get("is_rest"):
        return False, ""
    disc = (day.get("discipline") or "").lower()
    dur = day.get("duration_min") or 0
    txt = f"{day.get('intensity','')} {day.get('title','')}".lower()
    hard = any(k in txt for k in ("threshold", "vo2", "race", "tempo", "interval", "css"))
    if disc == "brick" or dur >= 120:
        return True, "long"
    if hard and dur >= 60:
        return True, "quality"
    return False, ""


def _recent_activities(days: int = _LOOKBACK_DAYS) -> list[dict[str, Any]] | None:
    """Recent activities, or None when Garmin could not be read.

    None matters: an unreachable Garmin is unknown, never "nothing was done", so
    every look-back nudge stays quiet rather than accusing him of a missed day.
    """
    try:
        load = garmin_source.get_recent_load(days)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(load, dict) or load.get("error"):
        return None
    acts = load.get("activities")
    return [a for a in acts if isinstance(a, dict)] if isinstance(acts, list) else None


def _wanted_sports(discipline: str) -> set[str]:
    """Activity sports that count as having done a planned discipline."""
    disc = (discipline or "").lower()
    return {"brick": {"bike", "run"},
            "recovery": {"bike", "run", "swim"}}.get(disc, {disc} if disc else set())


def _clock_minutes(value: Any) -> int | None:
    try:
        hours, minutes = str(value or "").strip().split(":")[:2]
        return int(hours) * 60 + int(minutes)
    except (ValueError, TypeError):
        return None


def _is_over(session: dict[str, Any], now: datetime.datetime) -> bool:
    """True once a planned session has had time to finish and reach Garmin."""
    now_min = now.hour * 60 + now.minute
    start = _clock_minutes(session.get("start_time"))
    if start is None:
        return (now.hour, now.minute) >= _EVENING
    try:
        duration = int(float(session.get("duration_min") or 0))
    except (TypeError, ValueError):
        duration = 0
    return now_min >= start + max(duration, 0) + _SYNC_GRACE_MIN


def _planned_sessions(date: str, primary: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Every workout planned for one date: the main session, the lift, the extras."""
    sessions: list[dict[str, Any]] = []
    day = primary if primary is not None else (db.get_plan_day(date) or {})
    disc = str(day.get("discipline") or "").lower()
    if day and not day.get("is_rest") and disc and disc not in {"rest", "race"}:
        sessions.append({"discipline": disc, "title": day.get("title") or disc,
                         "start_time": day.get("start_time"),
                         "duration_min": day.get("duration_min"), "kind": "main"})
    try:
        lift = db.get_plan_strength(date)
    except Exception:  # noqa: BLE001
        lift = None
    if lift:
        sessions.append({"discipline": "strength", "title": lift.get("title") or "Lift",
                         "start_time": lift.get("start_time"),
                         "duration_min": lift.get("duration_min"), "kind": "lift"})
    try:
        extras = db.get_plan_secondary(date)
    except Exception:  # noqa: BLE001
        extras = []
    for extra in extras or []:
        extra_disc = str(extra.get("discipline") or "").lower()
        if extra_disc and extra_disc != "rest":
            sessions.append({"discipline": extra_disc,
                             "title": extra.get("title") or extra_disc,
                             "start_time": extra.get("start_time"),
                             "duration_min": extra.get("duration_min"), "kind": "extra"})
    return sessions


def _open_sessions(date: str, activities: list[dict[str, Any]] | None,
                   now: datetime.datetime, primary: dict[str, Any] | None = None
                   ) -> list[dict[str, Any]]:
    """Today's planned sessions that should be finished by now and have no activity."""
    if activities is None:
        return []
    done: list[str] = [str(a.get("sport") or "").lower() for a in activities
                       if (a.get("date") or "") == date]
    open_sessions: list[dict[str, Any]] = []
    for session in _planned_sessions(date, primary):
        wanted = _wanted_sports(session["discipline"])
        hit = next((sport for sport in done if sport in wanted), None)
        if hit is not None:
            # One recording completes one planned session, so two rides planned
            # for the day are not both ticked by a single ride.
            done.remove(hit)
            continue
        if _is_over(session, now):
            open_sessions.append(session)
    return open_sessions


def _count_sport(activities: list[dict[str, Any]], sport: str, start: str, end: str) -> int:
    return sum(1 for a in activities
               if str(a.get("sport") or "").lower() == sport
               and start <= (a.get("date") or "") <= end)


def _missed_yesterday(today: datetime.date,
                      activities: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """Yesterday's swim or key session, if it was not done on or around its day.

    Matching is by sport with one day of tolerance either side: a swim done a day
    early or this morning still counts, and two planned swims need two recordings.
    """
    if activities is None:
        return None
    yesterday = today - datetime.timedelta(days=1)
    plan = db.get_plan_day(yesterday.isoformat()) or {}
    disc = str(plan.get("discipline") or "").lower()
    if not plan or plan.get("is_rest") or disc in {"", "rest", "race", "recovery"}:
        return None
    big, _ = _is_big(plan)
    if disc != "swim" and not big:
        return None
    window_start = today - datetime.timedelta(days=2)
    wanted = _wanted_sports(disc)
    planned = 0
    for offset in range(0, 2):                      # the day before, and yesterday
        day = window_start + datetime.timedelta(days=offset)
        row = db.get_plan_day(day.isoformat()) or {}
        if row and not row.get("is_rest") and _wanted_sports(row.get("discipline") or "") & wanted:
            planned += 1
    done = sum(1 for a in activities
               if str(a.get("sport") or "").lower() in wanted
               and window_start.isoformat() <= (a.get("date") or "") <= today.isoformat())
    if done >= planned:
        return None
    return {"discipline": disc, "title": plan.get("title") or disc, "key": big,
            "date": yesterday.isoformat()}


def week_swims(today: datetime.date,
               activities: list[dict[str, Any]] | None) -> dict[str, int] | None:
    """This week's swims (Monday to Sunday): planned, due before today, and done."""
    if activities is None:
        return None
    monday = today - datetime.timedelta(days=today.weekday())
    sunday = monday + datetime.timedelta(days=6)
    plan = db.get_plan(monday.isoformat(), sunday.isoformat())
    swim_days = [str(d.get("date")) for d in plan
                 if str(d.get("discipline") or "").lower() == "swim" and not d.get("is_rest")]
    try:
        swim_days += [str(s.get("date")) for s in
                      db.get_plan_secondary_range(monday.isoformat(), sunday.isoformat())
                      if str(s.get("discipline") or "").lower() == "swim"]
    except Exception:  # noqa: BLE001
        pass
    return {
        "planned": len(swim_days),
        "due": sum(1 for d in swim_days if d < today.isoformat()),
        "done": _count_sport(activities, "swim", monday.isoformat(), today.isoformat()),
    }


def review_state(now: datetime.datetime | None = None) -> dict[str, Any]:
    """What tonight's review would have to talk about.

    `signature` is stable through the day and changes once, at 20:30 local, when
    the day held training or a planned session is still open. The brief gate can
    add it to its own signature so a missed day is an event the coach reacts to.
    """
    now = now or config.local_now()
    today = now.date().isoformat()
    evening = (now.hour, now.minute) >= _NIGHTLY
    if not evening:
        return {"date": today, "evening": False, "open_sessions": [],
                "done_today": 0, "signature": None}
    activities = _recent_activities(2)
    done_today = (sum(1 for a in activities if (a.get("date") or "") == today)
                  if activities is not None else 0)
    open_sessions = _open_sessions(today, activities, now)
    labels = sorted(f"{s['kind']}:{s['discipline']}" for s in open_sessions)
    signature = (f"{today}|done:{done_today}|open:{','.join(labels)}"
                 if (done_today or open_sessions) else None)
    return {"date": today, "evening": True, "open_sessions": open_sessions,
            "done_today": done_today, "signature": signature}


def day_review_signature(now: datetime.datetime | None = None) -> str | None:
    """See `review_state`. None when there is nothing to review yet."""
    try:
        return review_state(now).get("signature")
    except Exception:  # noqa: BLE001
        return None


def _join(words: list[str]) -> str:
    if len(words) <= 1:
        return "".join(words)
    return ", ".join(words[:-1]) + " and " + words[-1]


def get_nudges() -> dict[str, Any]:
    now = config.local_now()
    today = now.date()
    tomorrow = today + datetime.timedelta(days=1)
    hour = now.hour
    evening = (hour, now.minute) >= _EVENING
    # Quiet hours: morning nudges only from 6am so frequent polling never pings pre-dawn.
    morning = 6 <= hour < 11

    today_plan = db.get_plan_day(today.isoformat()) or {}
    tmr_plan = db.get_plan_day(tomorrow.isoformat()) or {}
    nudges: list[dict[str, Any]] = []

    def add(kind, title, detail, priority):
        nudges.append({"id": kind, "kind": kind, "icon": "", "title": title,
                       "detail": detail, "priority": priority})

    # Activities are only pulled in the windows where a look-back nudge can fire,
    # and at most once per call, so frequent polling does not hammer Garmin.
    fetched: dict[str, Any] = {}

    def activities() -> list[dict[str, Any]] | None:
        if "acts" not in fetched:
            fetched["acts"] = _recent_activities()
        return fetched["acts"]

    # readiness / recovery (best-effort). Only pull it in the windows where a
    # readiness-based nudge can actually fire.
    readiness = {}
    if morning or evening:
        try:
            readiness = garmin_source.get_readiness() or {}
        except Exception:
            readiness = {}
    rec = (readiness.get("training_readiness") or {}).get("score")
    hrv_status = ((readiness.get("hrv") or {}).get("status") or "").upper()
    sleep_h = (readiness.get("sleep") or {}).get("hours")

    # 1) Big session TOMORROW: fuel tonight (the flagship nudge)
    big, _kind = _is_big(tmr_plan)
    if big and (evening or hour >= 12):
        try:
            from . import nutrition
            tgt = nutrition.daily_targets({"discipline": tmr_plan.get("discipline"),
                                           "duration_min": tmr_plan.get("duration_min"),
                                           "intensity": tmr_plan.get("intensity"),
                                           "title": tmr_plan.get("title"),
                                           "is_rest": tmr_plan.get("is_rest")})
            lo, hi = tgt["carb_range"]
            carbs = f" Aim for about {lo} to {hi} g of carbs across today and tomorrow."
        except Exception:
            carbs = ""
        what = str(tmr_plan.get("discipline") or "session")
        minutes = tmr_plan.get("duration_min")
        length = f", {minutes} min" if minutes else ""
        add("fuel_tomorrow", f"Big {what} tomorrow. Carb up tonight.",
            f"{tmr_plan.get('title') or what.title()}{length}.{carbs} "
            "Do not go into it short on fuel.", "high")

    # 2) Low recovery this morning: hold intensity
    if morning and isinstance(rec, (int, float)) and rec < 40:
        add("low_recovery", "Recovery is low. Keep today easy.",
            f"You woke at {round(rec)}. Keep it easy and aerobic today and save the "
            "hard work for a better day.", "high")
    elif morning and hrv_status in ("UNBALANCED", "LOW", "POOR"):
        add("hrv_low", "HRV is down this morning",
            "Keep today easy unless it comes back up.", "med")

    # 3) Sleep debt: protect tonight
    if isinstance(sleep_h, (int, float)) and sleep_h < 6 and (evening or morning):
        add("sleep_debt", "Protect your sleep tonight",
            f"Last night was about {sleep_h} h. Get to bed early tonight.", "med")

    # 4) A planned session that should be finished by now and has no activity.
    #    It waits for the session's own start time and length, so a 19:00 swim is
    #    not chased at 17:00, and it covers the lift and any extra session too.
    open_today: list[dict[str, Any]] = (
        _open_sessions(today.isoformat(), activities(), now, today_plan) if evening else [])
    if open_today:
        names = [("lift" if s["kind"] == "lift" else s["discipline"]) for s in open_today]
        first = open_today[0]
        title = (f"Today's {names[0]} is not logged yet" if len(names) == 1
                 else f"Today's {_join(names)} are not logged yet")
        add("unlogged", title,
            f"{first.get('title') or names[0]} is still open. Did you do it, or should "
            "Coach Steve reshape the rest of the week?", "med")

    # 5) Look back: yesterday's swim or key session was skipped.
    missed = _missed_yesterday(today, activities()) if morning else None

    # 6) Look back: the week is short on swims. Thursday and Friday leave time to fix it.
    swims = week_swims(today, activities()) if (today.weekday() in (3, 4) and 6 <= hour < 21) else None
    if swims and swims["planned"] and swims["done"] < swims["due"]:
        done, planned = swims["done"], swims["planned"]
        add("swim_count",
            f"{done} of {planned} swims done this week",
            "Swim frequency is what moves your weakest leg. Ask Coach Steve to fit "
            "the missed one in before Sunday.", "med")
        if missed and missed["discipline"] == "swim":
            missed = None                       # one nudge per problem
    if missed:
        if missed["discipline"] == "swim":
            add("missed_yesterday", "Yesterday's swim was missed",
                "Swims are the sessions to protect. Ask Coach Steve to fit it in this week.",
                "med")
        else:
            add("missed_yesterday", f"Yesterday's {missed['discipline']} was missed",
                f"{missed['title']} is a key session. Ask Coach Steve to move it or let it go.",
                "med")

    # 7) Tonight's review, only on a day that has something to review and only
    #    until the review has been written.
    if (hour, now.minute) >= _NIGHTLY:
        acts = activities()
        trained = bool(acts) and any((a.get("date") or "") == today.isoformat() for a in acts)
        if (trained or open_today) and not _nightly_written(today.isoformat()):
            add("nightly", "Wrap up today with Coach Steve",
                "Open Coach for tonight's recap and tomorrow's priority.", "low")

    order = {"high": 0, "med": 1, "low": 2}
    nudges.sort(key=lambda n: order.get(n["priority"], 3))
    return {"date": today.isoformat(), "local_time": now.strftime("%H:%M"), "nudges": nudges}


def nightly_meta_key() -> str:
    """Meta key holding the date of the last nightly review the coach wrote."""
    from . import coaching_contract
    return coaching_contract.scoped_meta_key("nightly_review_date")


def _nightly_written(today: str) -> bool:
    try:
        return db.get_meta(nightly_meta_key()) == today
    except Exception:  # noqa: BLE001
        return False
