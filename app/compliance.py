"""Plan adherence: what the plan asked for against what was actually done.

The plan lives in three tables (``plan_days``, ``plan_secondary`` and
``plan_strength``); what happened lives in Garmin, plus anything the athlete
logged by hand. This module lines the two up.

Everything that decides a number is a pure function taking plan rows and an
activity list, so it can be tested with no database and no network. The thin
fetchers at the bottom only read, and the three public entry points
(``report``, ``week_view``, ``coach_summary``) never raise.

Matching rules:

* A planned session is matched to a recorded activity of the same sport on the
  same day, or one day either side. A swim planned for Monday and swum on
  Tuesday is done, not missed.
* One activity completes at most one planned session, and the matching finds
  the largest number of completed sessions (two rides on one day cannot both be
  claimed by a single morning ride).
* A brick needs a ride and a run. Only one of them makes it partial.
* A matched activity shorter than half the planned time is partial.
* A tapped "Done" with no recorded activity does not count. The rest of the
  app treats completion the same way.
* If the activity list could not be read, nothing is called missed.
* A lift the plan itself marks "skip" (race day and the day before) is not a
  session.
"""
from __future__ import annotations

import datetime
import re
from typing import Any, Iterable

# The four rows of the Training screen, in display order.
SPORTS: tuple[str, ...] = ("swim", "bike", "run", "lift")

# Sessions a 70.3 block cannot do without. They count double in the weighted
# adherence figure that feeds race readiness.
KEY_KINDS: tuple[str, ...] = ("swim", "long_ride", "long_run", "brick")
KEY_WEIGHT = 2.0
SESSION_WEIGHT = 1.0
LIFT_WEIGHT = 0.5
OPTIONAL_WEIGHT = 0.5

TOLERANCE_DAYS = 1
# Shorter recordings (a watch started by accident) complete nothing.
MIN_ACTIVITY_MIN = 10.0
# Below this share of the planned time a matched session is only partial.
PARTIAL_BELOW = 0.5

MAX_WEEKS = 6
# Garmin hands back at most about a hundred activities, and duplicate syncs are
# dropped after that, so a list this long may have been cut short at its far end.
_FETCH_CAP_HINT = 75
_DAY_LABELS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

_PLAN_SPORT = {
    "swim": "swim", "swimming": "swim",
    "bike": "bike", "ride": "bike", "cycle": "bike", "cycling": "bike",
    "run": "run", "running": "run",
    "brick": "brick",
    "strength": "lift", "lift": "lift", "lifting": "lift",
    "recovery": "recovery",
}
_ACTIVITY_SPORT = {
    "swim": "swim", "bike": "bike", "run": "run",
    "strength": "lift", "lift": "lift",
}


# ------------------------------------------------------------------ helpers

def _date(value: Any) -> datetime.date | None:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _minutes(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    number = float(value)
    return number if number == number and 0 < number < 100_000 else 0.0


def monday_of(day: datetime.date) -> datetime.date:
    return day - datetime.timedelta(days=day.weekday())


def _pct(done: float, planned: float) -> int | None:
    return round(100 * done / planned) if planned > 0 else None


def _brick_run_minutes(structure: Any, total: float) -> float:
    """Minutes of the run leg, read from the plan's own "N min run" line."""
    text = structure.get("run") if isinstance(structure, dict) else None
    match = re.search(r"(\d{1,3})\s*min", str(text or ""))
    if not match:
        return 0.0
    return min(float(match.group(1)), total) if total else float(match.group(1))


def _kind(sport: str, title: str, intensity: str) -> str | None:
    lowered = title.lower()
    if sport == "swim":
        return "swim"
    if sport == "brick":
        return "brick"
    if sport == "bike" and (re.search(r"\blong\b", lowered) or intensity == "long"):
        return "long_ride"
    if sport == "run" and (re.search(r"\blong\b", lowered) or intensity == "long"):
        return "long_run"
    return None


# ----------------------------------------------------------- normalisation

def normalise_plan(plan_days: Iterable[dict[str, Any]] | None = None,
                   secondary: Iterable[dict[str, Any]] | None = None,
                   strength: Iterable[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Turn stored plan rows into one flat list of sessions to be matched.

    Rest days, the race itself and anything without a usable date are left
    out: none of them is a training session that can be done or missed.
    """
    sessions: list[dict[str, Any]] = []

    def add(row: Any, source: str, forced_sport: str | None = None) -> None:
        if not isinstance(row, dict):
            return
        day = _date(row.get("date"))
        if day is None:
            return
        discipline = str(row.get("discipline") or "").strip().lower()
        sport = forced_sport or _PLAN_SPORT.get(discipline)
        if sport is None or row.get("is_rest"):
            return
        if sport == "lift" and str(row.get("effort_level") or "").strip().lower() == "skip":
            return
        title = str(row.get("title") or "").strip()
        intensity = str(row.get("intensity") or "").strip().lower()
        minutes = _minutes(row.get("duration_min"))
        kind = _kind(sport, title, intensity)
        if sport == "brick":
            run_min = _brick_run_minutes(row.get("structure"), minutes)
            parts = {"bike": max(0.0, minutes - run_min), "run": run_min}
        elif sport == "recovery":
            parts = {"any": minutes}
        else:
            parts = {sport: minutes}
        if kind in KEY_KINDS:
            weight = KEY_WEIGHT
        elif sport == "lift":
            weight = LIFT_WEIGHT
        elif sport == "recovery":
            weight = OPTIONAL_WEIGHT
        else:
            weight = SESSION_WEIGHT
        suffix = row.get("id") if source == "extra" else day.isoformat()
        sessions.append({
            "key": f"{source}:{suffix}",
            "date": day.isoformat(),
            "sport": sport,
            "title": title or sport.title(),
            "minutes": round(minutes),
            "intensity": intensity or None,
            "kind": kind,
            "key_session": kind in KEY_KINDS,
            "optional": sport == "recovery",
            "weight": weight,
            "phase": row.get("phase") or None,
            "start_time": row.get("start_time") or None,
            "parts": parts,
        })

    for row in plan_days or []:
        add(row, "day")
    for row in secondary or []:
        add(row, "extra")
    for row in strength or []:
        add(row, "lift", "lift")
    sessions.sort(key=lambda s: (s["date"], s["key"]))
    return sessions


def normalise_activities(activities: Iterable[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Keep the activities that can complete a session, in a small fixed shape."""
    out: list[dict[str, Any]] = []
    for row in activities or []:
        if not isinstance(row, dict):
            continue
        day = _date(row.get("date") or row.get("start_local"))
        if day is None:
            continue
        raw_sport = str(row.get("sport") or "").strip().lower()
        sport = _ACTIVITY_SPORT.get(raw_sport, "other" if raw_sport else "")
        if not sport or raw_sport == "mobility":
            continue
        km = row.get("km")
        out.append({
            "date": day.isoformat(),
            "sport": sport,
            "minutes": _minutes(row.get("minutes")),
            "km": float(km) if isinstance(km, (int, float)) and not isinstance(km, bool) else None,
            "name": str(row.get("name") or ""),
            "start_local": row.get("start_local"),
            "end_local": row.get("activity_end_local"),
            "activity_id": row.get("activity_id"),
            "multisport_parent": row.get("multisport_parent"),
            "type_key": row.get("type_key"),
            "manual": bool(row.get("manual")),
        })
    out.sort(key=lambda a: (a["date"], str(a.get("start_local") or "")))
    return out


# ---------------------------------------------------------------- matching

def _best_matching(requirements: list[dict[str, Any]], activities: list[dict[str, Any]],
                   tolerance_days: int) -> dict[int, int]:
    """Requirement index -> activity index, completing as many as possible.

    Same-day pairs are settled first, then pairs a day apart are allowed to
    extend the matching. Augmenting paths keep every requirement that was
    already matched, so a late session never costs an on-time one.
    """
    edges: dict[int, list[tuple[int, float, int]]] = {}
    for r_index, requirement in enumerate(requirements):
        r_day = datetime.date.fromisoformat(requirement["date"])
        options = []
        for a_index, activity in enumerate(activities):
            if activity["minutes"] < MIN_ACTIVITY_MIN:
                continue
            wildcard = requirement["sport"] == "any"
            if wildcard:
                if activity["sport"] == "lift":
                    continue
            elif activity["sport"] != requirement["sport"]:
                continue
            gap = abs((datetime.date.fromisoformat(activity["date"]) - r_day).days)
            if gap > tolerance_days:
                continue
            planned = requirement["minutes"]
            mismatch = abs(activity["minutes"] - planned) / planned if planned > 0 else 0.0
            options.append((gap, mismatch, a_index))
        options.sort()
        edges[r_index] = options

    owner: dict[int, int] = {}           # activity index -> requirement index

    def augment(r_index: int, max_gap: int, seen: set[int]) -> bool:
        for gap, _, a_index in edges[r_index]:
            if gap > max_gap or a_index in seen:
                continue
            seen.add(a_index)
            if a_index not in owner or augment(owner[a_index], max_gap, seen):
                owner[a_index] = r_index
                return True
        return False

    # Named sports before the recovery wildcard, so an easy spin never takes
    # the ride a planned bike session needed.
    # On a day with two sessions of one sport the longer is settled first: one
    # long ride should complete the long ride, not the commute.
    order = sorted(range(len(requirements)),
                   key=lambda i: (requirements[i]["sport"] == "any", requirements[i]["date"],
                                  -requirements[i]["minutes"], i))
    for max_gap in range(0, tolerance_days + 1):
        for r_index in order:
            if r_index in owner.values():
                continue
            augment(r_index, max_gap, set())
    return {r_index: a_index for a_index, r_index in owner.items()}


def match(sessions: list[dict[str, Any]], activities: list[dict[str, Any]], *,
          today: datetime.date, tolerance_days: int = TOLERANCE_DAYS,
          activities_ok: bool = True,
          known_from: datetime.date | None = None) -> list[dict[str, Any]]:
    """Give every planned session a status and the activity that completed it.

    Status is one of ``done``, ``partial``, ``missed``, ``planned`` (today or
    later and not done yet) or ``unknown`` (in the past, but the activity list
    could not be read or does not reach back that far, so it is not called
    missed). ``known_from`` is the first day the activity list fully covers.
    """
    requirements: list[dict[str, Any]] = []
    for s_index, session in enumerate(sessions):
        for sport, minutes in session["parts"].items():
            requirements.append({"session": s_index, "sport": sport, "minutes": minutes,
                                 "date": session["date"]})
    pairs = _best_matching(requirements, activities, tolerance_days) if activities_ok else {}

    results: list[dict[str, Any]] = []
    by_session: dict[int, list[tuple[dict[str, Any], dict[str, Any] | None]]] = {}
    for r_index, requirement in enumerate(requirements):
        activity = activities[pairs[r_index]] if r_index in pairs else None
        by_session.setdefault(requirement["session"], []).append((requirement, activity))

    for s_index, session in enumerate(sessions):
        parts = by_session.get(s_index, [])
        matched = [(req, act) for req, act in parts if act is not None]
        done_min = sum(act["minutes"] for _, act in matched)
        day = datetime.date.fromisoformat(session["date"])
        if matched and len(matched) == len(parts):
            short = session["minutes"] > 0 and done_min < PARTIAL_BELOW * session["minutes"]
            status = "partial" if short else "done"
        elif matched:
            status = "partial"
        elif day >= today:
            status = "planned"
        elif not activities_ok or (known_from is not None and day < known_from):
            status = "unknown"
        else:
            status = "missed"
        results.append({
            **{k: v for k, v in session.items() if k != "parts"},
            "status": status,
            "done_min": round(done_min),
            "done_on": sorted({act["date"] for _, act in matched}),
            "parts": {req["sport"]: (None if act is None else
                                     {"date": act["date"], "minutes": round(act["minutes"]),
                                      "activity_id": act.get("activity_id"),
                                      "name": act.get("name")})
                      for req, act in parts},
        })
    return results


# ------------------------------------------------------------------- totals

_CREDIT = {"done": 1.0, "partial": 0.5, "missed": 0.0}


def _is_due(result: dict[str, Any]) -> bool:
    """A session counts toward adherence once it is done or its day has passed.

    ``missed`` is only ever given to a day already gone, so the three scored
    statuses are exactly the sessions that were due.
    """
    return result["status"] in _CREDIT


def _sport_minutes(results: list[dict[str, Any]]) -> dict[str, float]:
    """Planned minutes per display sport, a brick split into its ride and run."""
    planned = {sport: 0.0 for sport in SPORTS}
    for result in results:
        if result["sport"] == "brick":
            for sport, part in (result.get("planned_parts") or {}).items():
                if sport in planned:
                    planned[sport] += part
        elif result["sport"] in planned:
            planned[result["sport"]] += result["minutes"]
    return planned


def _attach_planned_parts(sessions: list[dict[str, Any]],
                          results: list[dict[str, Any]]) -> None:
    for session, result in zip(sessions, results):
        result["planned_parts"] = {k: round(v) for k, v in session["parts"].items()}


def _missed_row(result: dict[str, Any]) -> dict[str, Any]:
    return {"date": result["date"], "sport": result["sport"], "title": result["title"],
            "minutes": result["minutes"], "key": bool(result["key_session"]),
            "kind": result["kind"]}


def _tally(results: list[dict[str, Any]], activities: list[dict[str, Any]], *,
           start: datetime.date, end: datetime.date) -> dict[str, Any]:
    """Counts and minutes for the sessions and activities dated start..end."""
    lo, hi = start.isoformat(), end.isoformat()
    window = [r for r in results if lo <= r["date"] <= hi]
    acts = [a for a in activities if lo <= a["date"] <= hi]

    done_by_sport = {sport: 0.0 for sport in SPORTS}
    other_min = 0.0
    for activity in acts:
        if activity["sport"] in done_by_sport:
            done_by_sport[activity["sport"]] += activity["minutes"]
        else:
            other_min += activity["minutes"]
    planned_by_sport = _sport_minutes(window)

    counts = {"planned": 0, "done": 0, "partial": 0, "missed": 0, "upcoming": 0, "unknown": 0}
    session_sports = (*SPORTS, "brick")
    by_sport = {sport: {"planned": 0, "done": 0, "missed": 0} for sport in session_sports}
    key = {"planned": 0, "done": 0, "due": 0}
    weight_total = weight_done = 0.0
    missed: list[dict[str, Any]] = []
    for result in window:
        if result["optional"]:
            # An optional recovery spin is credit when done and nothing when not.
            if result["status"] in ("done", "partial"):
                weight_total += result["weight"]
                weight_done += result["weight"]
            continue
        status = result["status"]
        counts["planned"] += 1
        bucket = by_sport.get(result["sport"])
        if bucket is not None:
            bucket["planned"] += 1
        if result["key_session"]:
            key["planned"] += 1
        if status in ("done", "partial"):
            counts["done"] += 1
            if status == "partial":
                counts["partial"] += 1
            if bucket is not None:
                bucket["done"] += 1
        elif status == "missed":
            counts["missed"] += 1
            if bucket is not None:
                bucket["missed"] += 1
            missed.append(_missed_row(result))
        elif status == "planned":
            counts["upcoming"] += 1
        else:
            counts["unknown"] += 1
        if _is_due(result):
            weight_total += result["weight"]
            weight_done += result["weight"] * _CREDIT[status]
            if result["key_session"]:
                key["due"] += 1
                if status == "done":
                    key["done"] += 1

    planned_min = sum(planned_by_sport.values())
    done_min = sum(done_by_sport.values())
    return {
        "planned_min": round(planned_min),
        "done_min": round(done_min),
        "pct": _pct(done_min, planned_min),
        "other_min": round(other_min),
        "sessions": counts,
        "sessions_by_sport": by_sport,
        "minutes_by_sport": {sport: {"planned_min": round(planned_by_sport[sport]),
                                     "done_min": round(done_by_sport[sport])}
                             for sport in SPORTS},
        "key": {"planned": key["planned"], "due": key["due"], "done": key["done"],
                "hit_rate_pct": _pct(key["done"], key["due"])},
        "weighted_pct": _pct(weight_done, weight_total),
        "missed": missed,
    }


def _phase_of(results: list[dict[str, Any]]) -> str | None:
    phases = [r["phase"] for r in results if r.get("phase")]
    return max(set(phases), key=phases.count) if phases else None


def _longest_gap(activities: list[dict[str, Any]], start: datetime.date,
                 end: datetime.date) -> int:
    """Longest run of days in start..end with no recorded training at all."""
    trained = {a["date"] for a in activities if a["minutes"] >= MIN_ACTIVITY_MIN}
    longest = current = 0
    day = start
    while day <= end:
        current = 0 if day.isoformat() in trained else current + 1
        longest = max(longest, current)
        day += datetime.timedelta(days=1)
    return longest


# --------------------------------------------------------------- pure views

def build_report(sessions: list[dict[str, Any]], activities: list[dict[str, Any]], *,
                 today: datetime.date, weeks: int = 4, activities_ok: bool = True,
                 known_from: datetime.date | None = None) -> dict[str, Any]:
    """Planned against done for the last ``weeks`` full weeks plus this week so far.

    ``sessions`` comes from :func:`normalise_plan` and ``activities`` from
    :func:`normalise_activities`.
    """
    weeks = max(1, min(int(weeks), MAX_WEEKS))
    this_monday = monday_of(today)
    start = this_monday - datetime.timedelta(weeks=weeks)
    results = match(sessions, activities, today=today, activities_ok=activities_ok,
                    known_from=known_from)
    _attach_planned_parts(sessions, results)

    by_week = []
    for index in range(weeks + 1):
        week_start = start + datetime.timedelta(weeks=index)
        week_end = week_start + datetime.timedelta(days=6)
        tally = _tally(results, activities, start=week_start, end=week_end)
        in_week = [r for r in results
                   if week_start.isoformat() <= r["date"] <= week_end.isoformat()]
        by_week.append({
            "week_start": week_start.isoformat(),
            "week_end": week_end.isoformat(),
            "current": week_start == this_monday,
            "phase": _phase_of(in_week),
            **{k: tally[k] for k in ("planned_min", "done_min", "pct", "sessions",
                                     "sessions_by_sport", "minutes_by_sport", "key",
                                     "weighted_pct")},
        })

    # Totals count only what was due: up to yesterday, plus anything already
    # done today. Sessions later this week are not adherence yet.
    yesterday = today - datetime.timedelta(days=1)
    horizon = today + datetime.timedelta(days=TOLERANCE_DAYS)
    due_results = [r for r in results
                   if start.isoformat() <= r["date"] <= horizon.isoformat()
                   and (r["date"] < today.isoformat() or r["status"] in ("done", "partial"))]
    totals = _tally(due_results, activities, start=start, end=horizon)
    missed = sorted(totals.pop("missed"), key=lambda m: m["date"], reverse=True)
    has_plan = any(start.isoformat() <= s["date"] <= today.isoformat() for s in sessions)
    return {
        "weeks": weeks,
        "start": start.isoformat(),
        "end": today.isoformat(),
        "today": today.isoformat(),
        "tolerance_days": TOLERANCE_DAYS,
        "has_plan": has_plan,
        "activities_ok": bool(activities_ok),
        "activities_known_from": known_from.isoformat() if known_from else None,
        "totals": totals,
        "by_week": by_week,
        "missed": missed,
        "missed_key": [m for m in missed if m["key"]],
        "longest_gap_days": (_longest_gap(activities, start, yesterday)
                             if activities_ok and yesterday >= start else None),
    }


def build_week(sessions: list[dict[str, Any]], activities: list[dict[str, Any]], *,
               week_start: datetime.date, today: datetime.date, activities_ok: bool = True,
               known_from: datetime.date | None = None) -> dict[str, Any]:
    """One Monday-to-Sunday week for the Training screen."""
    week_start = monday_of(week_start)
    week_end = week_start + datetime.timedelta(days=6)
    days = [week_start + datetime.timedelta(days=i) for i in range(7)]
    results = match(sessions, activities, today=today, activities_ok=activities_ok,
                    known_from=known_from)
    _attach_planned_parts(sessions, results)
    tally = _tally(results, activities, start=week_start, end=week_end)
    lo, hi = week_start.isoformat(), week_end.isoformat()
    in_week = [r for r in results if lo <= r["date"] <= hi]

    trained: dict[tuple[str, str], float] = {}
    for activity in activities:
        if lo <= activity["date"] <= hi and activity["minutes"] >= MIN_ACTIVITY_MIN:
            slot = (activity["sport"], activity["date"])
            trained[slot] = trained.get(slot, 0.0) + activity["minutes"]

    # What is still owed on each day, per sport. A session done a day early or
    # late leaves no mark on its planned day: the filled cell sits on the day
    # it was actually done.
    owed: dict[tuple[str, str], str] = {}
    for result in in_week:
        for sport, part in result["parts"].items():
            if sport not in SPORTS or part is not None:
                continue
            state = "missed" if result["status"] in ("missed", "partial") \
                and result["date"] < today.isoformat() else "planned"
            slot = (sport, result["date"])
            if owed.get(slot) != "missed":
                owed[slot] = state

    by_sport = []
    for sport in SPORTS:
        cells: list[str | None] = []
        for day in days:
            slot = (sport, day.isoformat())
            cells.append("done" if slot in trained else owed.get(slot))
        minutes = tally["minutes_by_sport"][sport]
        by_sport.append({
            "sport": sport,
            "cells": cells,
            "done_min": minutes["done_min"],
            "planned_min": minutes["planned_min"],
            "done_h": round(minutes["done_min"] / 60, 1),
            "planned_h": round(minutes["planned_min"] / 60, 1),
        })

    listed = [{
        "date": r["date"], "sport": r["sport"], "title": r["title"],
        "status": r["status"], "planned_min": r["minutes"], "done_min": r["done_min"],
        "key": bool(r["key_session"]), "done_on": r["done_on"],
    } for r in in_week if not r["optional"] or r["status"] in ("done", "partial")]

    counts = tally["sessions"]
    return {
        "week_start": lo,
        "week_end": hi,
        "today": today.isoformat(),
        "is_current": week_start == monday_of(today),
        "phase": _phase_of(in_week),
        "has_plan": bool(in_week),
        "activities_ok": bool(activities_ok),
        "activities_known_from": known_from.isoformat() if known_from else None,
        "minutes": {"done": tally["done_min"], "planned": tally["planned_min"],
                    "pct": tally["pct"]},
        "sessions": {"done": counts["done"], "missed": counts["missed"],
                     "planned": counts["planned"], "partial": counts["partial"],
                     "upcoming": counts["upcoming"]},
        "hours_by_sport": {row["sport"]: {"done_h": row["done_h"],
                                          "planned_h": row["planned_h"]} for row in by_sport},
        "days": [day.isoformat() for day in days],
        "day_labels": list(_DAY_LABELS),
        "by_sport": by_sport,
        "session_list": listed,
        "missed": tally["missed"],
    }


def summarise_for_coach(report_data: dict[str, Any], *, max_missed: int = 12
                        ) -> dict[str, Any] | None:
    """The short block the coach reads every turn. ``None`` when it would mislead."""
    if not isinstance(report_data, dict) or not report_data.get("has_plan") \
            or not report_data.get("activities_ok"):
        return None
    totals = report_data["totals"]
    sessions_by_sport = {
        sport: {"planned": row["planned"], "done": row["done"]}
        for sport, row in totals["sessions_by_sport"].items() if row["planned"]
    }
    missed_key = report_data.get("missed_key") or []
    missed_by_sport: dict[str, int] = {}
    for row in missed_key:
        missed_by_sport[row["sport"]] = missed_by_sport.get(row["sport"], 0) + 1
    return {
        "window": {"start": report_data["start"], "end": report_data["end"],
                   "full_weeks": report_data["weeks"]},
        "minutes": {"planned": totals["planned_min"], "done": totals["done_min"],
                    "pct": totals["pct"]},
        "sessions": {"planned": totals["sessions"]["planned"],
                     "done": totals["sessions"]["done"],
                     "missed": totals["sessions"]["missed"]},
        "sessions_by_sport": sessions_by_sport,
        "key_sessions": {"due": totals["key"]["due"], "done": totals["key"]["done"],
                         "hit_rate_pct": totals["key"]["hit_rate_pct"]},
        "missed_key_sessions": [{"date": m["date"], "sport": m["sport"], "title": m["title"]}
                                for m in missed_key[:max_missed]],
        "missed_key_total": len(missed_key),
        "missed_key_by_sport": missed_by_sport,
        "by_week": [{"week_start": w["week_start"], "planned_min": w["planned_min"],
                     "done_min": w["done_min"], "sessions_planned": w["sessions"]["planned"],
                     "sessions_done": w["sessions"]["done"], "current": w["current"]}
                    for w in report_data["by_week"]],
        "longest_gap_days": report_data.get("longest_gap_days"),
        "basis": ("Computed in code from the stored plan and recorded activities. "
                  "A session counts when the same sport was recorded within one day of it."),
    }


# ------------------------------------------------------------ thin fetchers

def planned_sessions(start: datetime.date, end: datetime.date) -> list[dict[str, Any]]:
    """Every planned session for the active event between two dates."""
    from . import db
    lo, hi = start.isoformat(), end.isoformat()
    return normalise_plan(db.get_plan(lo, hi), db.get_plan_secondary_range(lo, hi),
                          db.get_plan_strength_range(lo, hi))


def fetch_activities(start: datetime.date, today: datetime.date
                     ) -> tuple[list[dict[str, Any]], bool, datetime.date | None]:
    """Recorded activities since ``start``, whether the read can be trusted,
    and the first day it fully covers (``None`` when it covers ``start``)."""
    from . import garmin_source
    # At least four weeks, so one quiet week is not mistaken for a failed read.
    days = max(28, (today - start).days + TOLERANCE_DAYS + 1)
    try:
        load = garmin_source.get_recent_load(days)
    except Exception:  # noqa: BLE001
        return [], False, None
    return activities_from_load(load, start=start, today=today)


def activities_from_load(load: Any, *, start: datetime.date, today: datetime.date
                         ) -> tuple[list[dict[str, Any]], bool, datetime.date | None]:
    """Normalise a ``garmin_source.get_recent_load`` result and judge its coverage.

    A failed Garmin read must never turn every planned session into a miss, so
    the list is trusted only when it is not flagged stale and holds at least
    one recorded activity. When it is sound but does not reach back to
    ``start`` (a shorter window, or Garmin's cap of about a hundred rows), the
    third value is the first day it does cover; sessions before that are
    reported as unknown rather than missed.
    """
    raw = load.get("activities") if isinstance(load, dict) else None
    if not isinstance(raw, list):
        return [], False, None
    activities = normalise_activities(raw)
    if load.get("stale"):
        # Garmin did not answer and this is an older list: recent days may be
        # missing from it, so it cannot prove a session was skipped.
        return activities, False, None
    measured = [a for a in raw if isinstance(a, dict) and not a.get("manual")]
    if not measured:
        return activities, False, None
    known_from: datetime.date | None = None
    period = load.get("period_days")
    if isinstance(period, int) and not isinstance(period, bool):
        covered_from = today - datetime.timedelta(days=period)
        if covered_from > start:
            known_from = covered_from
    dates = sorted(str(a.get("date") or "")[:10] for a in measured if a.get("date"))
    oldest = _date(dates[0]) if dates else None
    if len(measured) >= _FETCH_CAP_HINT and oldest is not None and oldest > start:
        # The oldest day in a capped list may itself be cut short.
        cut = oldest + datetime.timedelta(days=1)
        known_from = cut if known_from is None else max(known_from, cut)
    return activities, True, known_from


def _today(today: Any = None) -> datetime.date:
    if isinstance(today, datetime.date):
        return today
    parsed = _date(today)
    if parsed is not None:
        return parsed
    from . import config
    return config.local_today()


def report(weeks: int = 4, today: Any = None, *, load: Any = None) -> dict[str, Any]:
    """Live adherence report. Never raises; ``error`` is set when it cannot be built."""
    try:
        day = _today(today)
        try:
            weeks = int(weeks)
        except (TypeError, ValueError):
            weeks = 4
        weeks = max(1, min(weeks, MAX_WEEKS))
        start = monday_of(day) - datetime.timedelta(weeks=weeks)
        sessions = planned_sessions(start - datetime.timedelta(days=TOLERANCE_DAYS),
                                    monday_of(day) + datetime.timedelta(days=6))
        if load is not None:
            activities, ok, known_from = activities_from_load(load, start=start, today=day)
        else:
            activities, ok, known_from = fetch_activities(start, day)
        return build_report(sessions, activities, today=day, weeks=weeks,
                            activities_ok=ok, known_from=known_from)
    except Exception as error:  # noqa: BLE001
        return {"error": f"{type(error).__name__}: {error}", "has_plan": False,
                "activities_ok": False}


def week_view(week_start: Any = None, today: Any = None, *, load: Any = None
              ) -> dict[str, Any]:
    """One week for the Training screen. Defaults to the current week. Never raises."""
    try:
        day = _today(today)
        start = monday_of(_date(week_start) or day)
        end = start + datetime.timedelta(days=6)
        sessions = planned_sessions(start - datetime.timedelta(days=TOLERANCE_DAYS),
                                    end + datetime.timedelta(days=TOLERANCE_DAYS))
        known_from = None
        if start > day:
            activities, ok = [], True          # a future week has nothing to read
        elif load is not None:
            activities, ok, known_from = activities_from_load(load, start=start, today=day)
        else:
            activities, ok, known_from = fetch_activities(start, day)
        return build_week(sessions, activities, week_start=start, today=day,
                          activities_ok=ok, known_from=known_from)
    except Exception as error:  # noqa: BLE001
        return {"error": f"{type(error).__name__}: {error}", "has_plan": False,
                "activities_ok": False}


def coach_summary(today: Any = None) -> dict[str, Any] | None:
    """Last four weeks of planned against done, short enough for every coach turn.

    Returns ``None`` when there is no plan in the window or the activity list
    could not be read. Never raises.
    """
    try:
        return summarise_for_coach(report(4, today))
    except Exception:  # noqa: BLE001
        return None
