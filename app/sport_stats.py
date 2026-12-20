"""The numbers behind the Stats tab: Swim, Bike, Run, Lift and an overall block.

Stats is the one technical screen in the app, so this module is allowed to be
dense. It is not allowed to guess. Every figure is either read from Garmin or
Hevy through the modules that already own those sources, or computed here from
those readings with the arithmetic visible. A figure that cannot be supported
is returned as ``None`` beside ``has_data: False`` and, where it helps, a
``reason``; it is never filled in.

Layout:

* pure builders (``swim_section``, ``bike_section``, ``run_section``,
  ``lift_section``, ``overall_block``, ``build``) take already-fetched data, so
  tests need no network;
* ``collect`` reads each source on its own, in parallel, and records a failure
  against that source instead of raising;
* ``get`` adds a short cache for the route.

Weeks are Monday to Sunday, oldest first, and always zero-filled: a week with
no swim is a row of zeros, not a missing row, so a gap is visible in a chart.
The last row is the current week and is marked ``partial``.
"""
from __future__ import annotations

import datetime
import importlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from . import lifting_rules, lifting_stats, strength_visual
from . import strength_weights as sw

MIN_WEEKS, MAX_WEEKS, DEFAULT_WEEKS = 4, 26, 12

# Sanity bands. A session outside its band still counts toward volume; it is
# only kept out of the pace or speed trend, where one mislabelled activity
# (a drill-only swim, a ride recorded as a run) would bend the whole line.
_SWIM_PACE_S_PER_100M = (55.0, 300.0)
_RUN_PACE_S_PER_KM = (150.0, 600.0)
_BIKE_KMH = (8.0, 65.0)
_MIN_SWIM_M, _MIN_RUN_KM, _MIN_BIKE_KM = 200.0, 1.0, 5.0

_RACE_KM = {"5K": 5.0, "10K": 10.0, "Half": 21.0975, "Marathon": 42.195}

# Lifts that carry a meaningful strength trend. Isolation work moves too
# little, too noisily, for an estimated max to say anything.
_COMPOUND = frozenset({"squat", "hinge", "lunge", "push_horizontal", "push_vertical",
                       "pull_vertical", "pull_horizontal"})
MAX_MAIN_LIFTS = 6

_CACHE_TTL_S = 120
_CACHE: dict[int, tuple[float, dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()


# ------------------------------------------------------------------ small helpers

def clamp_weeks(value: Any) -> int:
    try:
        weeks = int(value)
    except (TypeError, ValueError):
        return DEFAULT_WEEKS
    return max(MIN_WEEKS, min(MAX_WEEKS, weeks))


def monday_of(day: datetime.date) -> datetime.date:
    return day - datetime.timedelta(days=day.weekday())


def week_starts(today: datetime.date, weeks: int) -> list[datetime.date]:
    """The Mondays of the last ``weeks`` weeks, oldest first, ending this week."""
    last = monday_of(today)
    return [last - datetime.timedelta(weeks=weeks - 1 - i) for i in range(weeks)]


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if number == number and abs(number) != float("inf") else None


def _whole(value: Any) -> int | float | None:
    """A count or percentage as an int when it is one, so JSON reads 40, not 40.0."""
    number = _num(value)
    if number is None:
        return None
    return int(number) if number == int(number) else round(number, 1)


def _pos(value: Any) -> float | None:
    number = _num(value)
    return number if number is not None and number > 0 else None


def _date(value: Any) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def clock(seconds: Any) -> str | None:
    """'1:57' or '1:39:20'. None when there is nothing to show."""
    value = _pos(seconds)
    if value is None:
        return None
    total = int(round(value))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def clock_to_seconds(text: Any) -> int | None:
    """Read '1:57', '4:41/km' or '1:39:20' back into seconds."""
    parts = str(text or "").strip().split("/")[0].strip().split(":")
    if not 2 <= len(parts) <= 3:
        return None
    try:
        numbers = [int(p) for p in parts]
    except ValueError:
        return None
    if any(n < 0 for n in numbers) or any(n >= 60 for n in numbers[1:]):
        return None
    total = 0
    for number in numbers:
        total = total * 60 + number
    return total or None


def _empty(reason: str | None = None, **extra: Any) -> dict[str, Any]:
    return {"has_data": False, **extra, **({"reason": reason} if reason else {})}


# ------------------------------------------------------------ Garmin activities

def normalise_activity(raw: Any, *, bucket: Callable[[Any, Any], str]) -> dict[str, Any] | None:
    """One Garmin activity-list record in the shape the rest of the app uses.

    Same keys as ``garmin_source.get_recent_load`` writes (so adherence can
    read the list too), plus ``moving_minutes``: a pool swim's timer runs
    through the rests at the wall, and a pace taken from it is slower than
    anything the athlete swam.
    """
    if not isinstance(raw, dict):
        return None
    start = str(raw.get("startTimeLocal") or "")
    if len(start) < 10 or _date(start) is None:
        return None
    type_key = (raw.get("activityType") or {}).get("typeKey") \
        if isinstance(raw.get("activityType"), dict) else None
    duration = _pos(raw.get("duration")) or 0.0
    moving = _pos(raw.get("movingDuration"))
    distance = _pos(raw.get("distance"))
    entry: dict[str, Any] = {
        "date": start[:10],
        "start_local": raw.get("startTimeLocal"),
        "activity_end_local": None,
        "name": raw.get("activityName"),
        "sport": bucket(type_key, raw.get("activityName")),
        "type_key": type_key,
        "km": round(distance / 1000, 2) if distance else None,
        "minutes": round(duration / 60, 1),
        "moving_minutes": (round(moving / 60, 1)
                           if moving and (not duration or moving <= duration * 1.02) else None),
        "hr_avg": int(raw["averageHR"]) if _pos(raw.get("averageHR")) else None,
        "hr_max": int(raw["maxHR"]) if _pos(raw.get("maxHR")) else None,
        "load": _pos(raw.get("activityTrainingLoad")),
        "activity_id": raw.get("activityId"),
        "source": "measured",
        "provider": "Strava" if raw.get("_tc_provider") == "Strava" else "Garmin",
    }
    power = _pos(raw.get("avgPower")) or _pos(raw.get("averagePower"))
    if power:
        entry["avg_power_w"] = int(power)
    norm = _pos(raw.get("normPower")) or _pos(raw.get("normalizedPower"))
    if norm:
        entry["norm_power_w"] = int(norm)
    return entry


def _page_activities(client: Any, cutoff: str, *, page_size: int,
                     max_pages: int) -> tuple[list[Any], bool, int]:
    """Walk a client's activity list back to ``cutoff``: ``(rows, truncated, pages)``.

    Raises when the first page cannot be read. A later page failing ends the
    walk and is reported as truncated, as is running out of pages.
    """
    rows: list[Any] = []
    pages = 0
    for page in range(max(1, max_pages)):
        try:
            raw = client.get_activities(page * page_size, page_size)
        except Exception:
            if page == 0:
                raise
            return rows, True, pages
        if not isinstance(raw, list):
            if page == 0:
                raise RuntimeError("Garmin returned no activity list")
            return rows, True, pages
        pages += 1
        rows.extend(raw)
        reached = any(isinstance(r, dict) and len(str(r.get("startTimeLocal") or "")) >= 10
                      and str(r["startTimeLocal"])[:10] < cutoff for r in raw)
        if reached or len(raw) < page_size:
            return rows, False, pages
    return rows, True, pages


def fetch_activities(days: int, *, today: datetime.date | None = None, client: Any = None,
                     page_size: int = 100, max_pages: int = 6) -> dict[str, Any]:
    """Every activity in the last ``days``, read far enough back to cover them.

    ``garmin_source.get_recent_load`` reads one page of 100, which is about ten
    weeks for this athlete and silently truncates a twelve-week chart. The rows
    here come from ``garmin_source.activity_history``, the shared deep read the
    fitness curves also use, so a Stats load does not page Garmin twice. They
    are classified, split into brick legs and de-duplicated with
    ``garmin_source``'s own helpers, so the sport totals match the rest of the
    app.

    A ``client`` passed in is paged directly instead (tests, and a fallback if
    the shared read is ever absent). Raises when Garmin does not answer at all;
    a read that stopped short of the window is reported as ``truncated``.
    """
    from . import config, garmin_source
    real_today = config.local_today()
    today = today or real_today
    cutoff = (today - datetime.timedelta(days=days)).isoformat()
    history = getattr(garmin_source, "activity_history", None)
    pages: int | None = None
    if client is None and callable(history):
        # The shared read counts back from the real date; reach further when
        # ``today`` was pinned to an earlier one.
        answer = history(days + max(0, (real_today - today).days))
        raw_rows = answer.get("activities") if isinstance(answer, dict) else None
        if not isinstance(raw_rows, list):
            raise RuntimeError("Garmin returned no activity list")
        truncated = not answer.get("complete", True)
        c = garmin_source.get_client()
    else:
        c = client if client is not None else garmin_source.get_client()
        raw_rows, truncated, pages = _page_activities(c, cutoff, page_size=page_size,
                                                      max_pages=max_pages)
    entries: list[dict[str, Any]] = []
    for record in raw_rows:
        entry = normalise_activity(record, bucket=garmin_source._bucket)
        if entry is None or not cutoff <= entry["date"] <= today.isoformat():
            continue
        try:
            entry["activity_end_local"] = garmin_source._activity_end_local(
                record.get("startTimeLocal"),
                record.get("elapsedDuration") or record.get("duration"))
        except Exception:  # noqa: BLE001 - the end time is a courtesy to other readers
            pass
        if "multi" in str(entry["type_key"] or "").lower():
            legs = garmin_source._multisport_legs(c, entry["activity_id"])
            if legs:
                for index, leg in enumerate(legs, 1):
                    entries.append({
                        **{k: entry[k] for k in ("date", "start_local", "activity_end_local")},
                        "name": f"{entry['name'] or 'Multisport'} · {leg.get('sport')}",
                        "sport": leg.get("sport"), "type_key": leg.get("type_key"),
                        "km": leg.get("km"), "minutes": leg.get("minutes") or 0,
                        "moving_minutes": None,
                        "hr_avg": leg.get("hr_avg"), "hr_max": leg.get("hr_max"),
                        "load": None, "activity_id": leg.get("activity_id"),
                        "multisport_parent": entry["activity_id"], "leg": index,
                        "source": "measured", "provider": "Garmin",
                        **({"avg_power_w": leg["avg_power_w"]}
                           if leg.get("avg_power_w") else {}),
                    })
                continue
        entries.append(entry)
    try:
        entries = garmin_source._dedupe_synced_activities(entries)
    except Exception:  # noqa: BLE001 - a duplicate row is better than no stats
        pass
    try:
        from . import db
        seen = {(a["date"], a["sport"]) for a in entries}
        for manual in db.get_manual_activities(cutoff, today.isoformat()):
            if (manual["date"], manual["sport"]) in seen:
                continue
            sport = ("mobility" if garmin_source._is_mobility(manual.get("name"), manual["sport"])
                     else manual["sport"])
            entries.append({
                "date": manual["date"], "start_local": None, "activity_end_local": None,
                "name": manual.get("name") or f"{manual['sport']} (logged)",
                "sport": sport, "type_key": manual["sport"], "km": manual.get("km"),
                "minutes": manual.get("minutes") or 0, "moving_minutes": None,
                "hr_avg": manual.get("hr_avg"), "hr_max": None, "load": None,
                "activity_id": None, "manual": True, "manual_id": manual.get("id"),
                "source": "self-reported", "provider": None,
            })
    except Exception:  # noqa: BLE001 - hand-logged sessions are a bonus
        pass
    entries.sort(key=lambda a: a["date"], reverse=True)
    return {"activities": entries, "period_days": days, "truncated": truncated,
            "pages": pages, "count": len(entries)}


# ------------------------------------------------------------- weekly machinery

def _of_sport(activities: Any, sport: str, starts: list[datetime.date],
              today: datetime.date) -> list[dict[str, Any]]:
    lo, hi = starts[0].isoformat(), today.isoformat()
    out = []
    for activity in activities if isinstance(activities, (list, tuple)) else []:
        if not isinstance(activity, dict) or activity.get("sport") != sport:
            continue
        date = str(activity.get("date") or "")[:10]
        if _date(date) is None or not lo <= date <= hi:
            continue
        out.append(activity)
    return out


def _swim_seconds(activity: dict[str, Any]) -> float | None:
    minutes = _pos(activity.get("moving_minutes")) or _pos(activity.get("minutes"))
    return minutes * 60 if minutes else None


def _rate(activity: dict[str, Any], sport: str) -> tuple[float, float] | None:
    """``(seconds, distance)`` for a session that may enter the pace trend.

    Distance is metres for a swim and kilometres otherwise.
    """
    km = _pos(activity.get("km"))
    if not km:
        return None
    if sport == "swim":
        seconds, metres = _swim_seconds(activity), km * 1000
        if not seconds or metres < _MIN_SWIM_M:
            return None
        pace = seconds / (metres / 100)
        return (seconds, metres) if _SWIM_PACE_S_PER_100M[0] <= pace <= _SWIM_PACE_S_PER_100M[1] else None
    minutes = _pos(activity.get("minutes"))
    if not minutes:
        return None
    seconds = minutes * 60
    if sport == "run":
        if km < _MIN_RUN_KM:
            return None
        pace = seconds / km
        return (seconds, km) if _RUN_PACE_S_PER_KM[0] <= pace <= _RUN_PACE_S_PER_KM[1] else None
    if sport == "bike":
        moving = _pos(activity.get("moving_minutes"))
        seconds = (moving or minutes) * 60
        if km < _MIN_BIKE_KM:
            return None
        kmh = km / (seconds / 3600)
        return (seconds, km) if _BIKE_KMH[0] <= kmh <= _BIKE_KMH[1] else None
    return None


def _weekly(acts: list[dict[str, Any]], sport: str, starts: list[datetime.date],
            today: datetime.date) -> list[dict[str, Any]]:
    """One zero-filled row per week for a sport."""
    this_week = monday_of(today)
    rows = []
    for start in starts:
        end = start + datetime.timedelta(days=6)
        week = [a for a in acts if start.isoformat() <= str(a["date"])[:10] <= end.isoformat()]
        minutes = sum(_pos(a.get("minutes")) or 0.0 for a in week)
        km = sum(_pos(a.get("km")) or 0.0 for a in week)
        loads = [_pos(a.get("load")) for a in week]
        hr_weight = hr_total = 0.0
        for a in week:
            hr, mins = _pos(a.get("hr_avg")), _pos(a.get("minutes"))
            if hr and mins:
                hr_weight += mins
                hr_total += hr * mins
        row: dict[str, Any] = {
            "week_of": start.isoformat(),
            "partial": start == this_week,
            "sessions": len(week),
            "minutes": round(minutes),
            "hours": round(minutes / 60, 2),
            "km": round(km, 1),
            "load": round(sum(v for v in loads if v)) if any(loads) else None,
            "hr_avg": round(hr_total / hr_weight) if hr_weight else None,
        }
        rated = [r for r in (_rate(a, sport) for a in week) if r]
        seconds = sum(r[0] for r in rated)
        distance = sum(r[1] for r in rated)
        if sport == "swim":
            row["meters"] = round(km * 1000)
            pace = seconds / (distance / 100) if distance else None
            row["sec_per_100m"] = round(pace) if pace else None
            row["pace_label"] = clock(pace)
        elif sport == "run":
            pace = seconds / distance if distance else None
            row["sec_per_km"] = round(pace) if pace else None
            row["pace_label"] = clock(pace)
        elif sport == "bike":
            row["kmh"] = round(distance / (seconds / 3600), 1) if seconds and distance else None
            p_weight = p_total = 0.0
            norms = []
            for a in week:
                power, mins = _pos(a.get("avg_power_w")), _pos(a.get("minutes"))
                if power and mins:
                    p_weight += mins
                    p_total += power * mins
                if _pos(a.get("norm_power_w")):
                    norms.append(int(a["norm_power_w"]))
            row["avg_power_w"] = round(p_total / p_weight) if p_weight else None
            row["best_norm_power_w"] = max(norms) if norms else None
        rows.append(row)
    return rows


def _trend(rows: list[dict[str, Any]], key: str, *, unit: str, lower_is_better: bool | None,
           label: Callable[[Any], str | None] | None = None,
           totals: bool = False) -> dict[str, Any]:
    """Summary of one weekly column: latest, first, change and best.

    ``change`` is latest minus first over the weeks that have a value. For a
    rate (pace, speed, power) the current, partial week is included: its pace
    is as real as any other. ``totals=True`` is for a column that adds up over
    the week (hours, tonnage): Tuesday's running total is not a small week, so
    the summary is taken over finished weeks only and a window of zeros is
    ``has_data: False``. The series always carries every row.
    ``lower_is_better=None`` is for a column with no good direction (average
    heart rate): it gets a change but no ``improving`` and no ``best``.
    """
    points = [(r["week_of"], r[key]) for r in rows if _num(r.get(key)) is not None
              and not (totals and r.get("partial"))]
    if totals and not any(_num(r.get(key)) for r in rows):
        points = []
    series = [{"week_of": r["week_of"], "partial": bool(r.get("partial")),
               "value": r.get(key),
               **({"label": label(r.get(key))} if label else {})} for r in rows]
    if not points:
        return {"has_data": False, "unit": unit, "lower_is_better": lower_is_better,
                "latest": None, "latest_label": None, "latest_week_of": None,
                "first": None, "change": None, "improving": None,
                "best": None, "best_label": None, "best_week_of": None,
                "weeks_with_data": 0, "series": series}
    first, latest = points[0], points[-1]
    best = (None if lower_is_better is None
            else (min if lower_is_better else max)(points, key=lambda p: p[1]))
    change = round(latest[1] - first[1], 1) if len(points) >= 2 else None
    improving = None
    if change and lower_is_better is not None:
        improving = (change < 0) if lower_is_better else (change > 0)
    return {
        "has_data": True, "unit": unit, "lower_is_better": lower_is_better,
        "latest": latest[1], "latest_label": label(latest[1]) if label else None,
        "latest_week_of": latest[0],
        "first": first[1], "change": change, "improving": improving,
        "best": best[1] if best else None,
        "best_label": label(best[1]) if (best and label) else None,
        "best_week_of": best[0] if best else None,
        "weeks_with_data": len(points), "series": series,
    }


def _longest(acts: list[dict[str, Any]], by: str, sport: str) -> dict[str, Any]:
    key = "km" if by == "distance" else "minutes"
    pool = [a for a in acts if _pos(a.get(key))]
    if not pool:
        return {"has_data": False, "by": by, "date": None, "name": None, "km": None,
                "minutes": None, "hours": None, "activity_id": None,
                **({"meters": None} if sport == "swim" else {})}
    top = max(pool, key=lambda a: (float(a[key]), str(a.get("date"))))
    km, minutes = _pos(top.get("km")), _pos(top.get("minutes"))
    out = {
        "has_data": True, "by": by, "date": str(top.get("date"))[:10],
        "name": top.get("name"), "km": round(km, 2) if km else None,
        "minutes": round(minutes) if minutes else None,
        "hours": round(minutes / 60, 2) if minutes else None,
        "activity_id": top.get("activity_id"),
    }
    if sport == "swim":
        out["meters"] = round(km * 1000) if km else None
    return out


def _totals(rows: list[dict[str, Any]]) -> dict[str, Any]:
    full = [r for r in rows if not r["partial"]]
    hours = sum(r["hours"] for r in rows)
    return {
        "sessions": sum(r["sessions"] for r in rows),
        "hours": round(hours, 1),
        "km": round(sum(r["km"] for r in rows), 1),
        "avg_hours_per_week": round(sum(r["hours"] for r in full) / len(full), 2) if full else None,
        "avg_km_per_week": round(sum(r["km"] for r in full) / len(full), 1) if full else None,
        "avg_sessions_per_week": (round(sum(r["sessions"] for r in full) / len(full), 1)
                                  if full else None),
        "full_weeks": len(full),
    }


def _base(activities: Any, sport: str, today: datetime.date, weeks: int) -> dict[str, Any]:
    starts = week_starts(today, weeks)
    acts = _of_sport(activities, sport, starts, today)
    rows = _weekly(acts, sport, starts, today)
    return {
        "has_data": bool(acts), "error": None, "sport": sport, "weeks": weeks,
        "weekly": rows, "totals": _totals(rows),
        "longest_distance": _longest(acts, "distance", sport),
        "longest_duration": _longest(acts, "duration", sport),
        "_acts": acts,
    }


def _goal(text: Any, unit: str) -> dict[str, Any]:
    seconds = clock_to_seconds(text)
    return {"has_data": seconds is not None, "unit": unit, "value": seconds,
            "label": clock(seconds)}


# ------------------------------------------------------------------ sport sections

def swim_section(activities: Any, *, today: datetime.date, weeks: int,
                 targets: Any = None) -> dict[str, Any]:
    section = _base(activities, "swim", today, weeks)
    acts = section.pop("_acts")
    section["longest"] = section["longest_distance"]
    section["pace_trend"] = _trend(section["weekly"], "sec_per_100m", unit="sec_per_100m",
                                   lower_is_better=True, label=clock)
    moving = sum(1 for a in acts if _pos(a.get("moving_minutes")))
    section["pace_basis"] = ("moving_time" if acts and moving == len(acts)
                             else "mixed" if moving else "elapsed_time")
    # Critical swim speed is defined by a timed 400 m and a timed 200 m. Neither
    # is in an activity summary, and an average training pace is not a threshold.
    section["css"] = _empty(
        "Needs a timed 400 m and 200 m. Average pace is not a threshold.",
        unit="sec_per_100m", value=None, label=None)
    section["goal_pace"] = _goal((targets or {}).get("swim_goal_per_100m")
                                 if isinstance(targets, dict) else None, "sec_per_100m")
    return section


def bike_section(activities: Any, *, today: datetime.date, weeks: int,
                 markers: Any = None, zones: Any = None, targets: Any = None) -> dict[str, Any]:
    section = _base(activities, "bike", today, weeks)
    acts = section.pop("_acts")
    section["longest"] = section["longest_duration"]
    section["speed_trend"] = _trend(section["weekly"], "kmh", unit="kmh",
                                    lower_is_better=False)
    section["power_trend"] = _trend(section["weekly"], "avg_power_w", unit="watts",
                                    lower_is_better=False)
    section["hr_trend"] = _trend(section["weekly"], "hr_avg", unit="bpm",
                                 lower_is_better=None)
    with_norm = [a for a in acts if _pos(a.get("norm_power_w"))]
    if with_norm:
        top = max(with_norm, key=lambda a: a["norm_power_w"])
        section["best_norm_power"] = {
            "has_data": True, "watts": int(top["norm_power_w"]),
            "date": str(top.get("date"))[:10], "name": top.get("name"),
            "minutes": round(_pos(top.get("minutes")) or 0) or None,
            "activity_id": top.get("activity_id")}
    else:
        section["best_norm_power"] = _empty(watts=None, date=None, name=None, minutes=None,
                                            activity_id=None)
    markers = markers if isinstance(markers, dict) else {}
    zones = zones if isinstance(zones, dict) else {}
    ftp = _pos(markers.get("cycling_ftp_w")) or _pos(zones.get("ftp_w"))
    section["ftp"] = {"has_data": ftp is not None, "watts": round(ftp) if ftp else None,
                      "source": "Garmin" if ftp else None}
    vo2 = _pos(markers.get("vo2_max_cycling"))
    section["vo2max"] = {"has_data": vo2 is not None, "value": round(vo2, 1) if vo2 else None}
    band = (targets or {}).get("bike_hr_bpm") if isinstance(targets, dict) else None
    ok = (isinstance(band, (list, tuple)) and len(band) == 2
          and all(_pos(v) for v in band))
    section["goal_hr"] = {"has_data": bool(ok), "unit": "bpm",
                          "low": int(band[0]) if ok else None,
                          "high": int(band[1]) if ok else None}
    return section


def race_predictions(markers: Any) -> dict[str, Any]:
    """Garmin's race predictions with seconds and the pace they imply."""
    raw = markers.get("race_predictions") if isinstance(markers, dict) else None
    items = []
    for name, km in _RACE_KM.items():
        seconds = clock_to_seconds((raw or {}).get(name)) if isinstance(raw, dict) else None
        if not seconds:
            continue
        items.append({"distance": name, "km": km, "seconds": seconds, "label": clock(seconds),
                      "pace_sec_per_km": round(seconds / km),
                      "pace_label": clock(seconds / km)})
    return {"has_data": bool(items), "source": "Garmin" if items else None, "items": items}


def run_section(activities: Any, *, today: datetime.date, weeks: int,
                markers: Any = None, zones: Any = None, targets: Any = None) -> dict[str, Any]:
    section = _base(activities, "run", today, weeks)
    section.pop("_acts")
    section["longest"] = section["longest_distance"]
    section["pace_trend"] = _trend(section["weekly"], "sec_per_km", unit="sec_per_km",
                                   lower_is_better=True, label=clock)
    section["hr_trend"] = _trend(section["weekly"], "hr_avg", unit="bpm",
                                 lower_is_better=None)
    markers = markers if isinstance(markers, dict) else {}
    zones = zones if isinstance(zones, dict) else {}
    vo2 = _pos(markers.get("vo2_max_running"))
    section["vo2max"] = {"has_data": vo2 is not None, "value": round(vo2, 1) if vo2 else None,
                         "as_of": markers.get("vo2_as_of") if vo2 else None}
    section["race_predictions"] = race_predictions(markers)
    speed, lt_hr = _pos(zones.get("lt_speed_mps")), _pos(zones.get("lt_hr"))
    pace = 1000.0 / speed if speed else None
    section["threshold"] = {
        "has_data": bool(pace or lt_hr),
        "pace_sec_per_km": round(pace) if pace else None,
        "pace_label": clock(pace),
        "hr_bpm": round(lt_hr) if lt_hr else None,
        "source": "Garmin" if (pace or lt_hr) else None,
    }
    section["goal_pace"] = _goal((targets or {}).get("run_goal_min_per_km")
                                 if isinstance(targets, dict) else None, "sec_per_km")
    return section


# ------------------------------------------------------------------ lift section

def _balance_line(ratio: float | None, push: int, pull: int) -> str:
    if not push and not pull:
        return "No push or pull sets in this window."
    if ratio is None:
        return "No pressing sets in this window."
    if ratio >= 1.5:
        return "Pull heavy."
    if ratio >= 1.0:
        return "Balanced."
    return "Push heavy."


def localise_workouts(workouts: Any, tz: Any) -> list[dict[str, Any]]:
    """Hevy workouts with ``start_time`` moved into the athlete's zone.

    Hevy stores UTC and ``lifting_stats`` files a session by the first ten
    characters of its start. A Sunday evening lift on the west coast is already
    Monday in UTC, which would put it in next week's tonnage. The copies made
    here carry a local timestamp, so every reader downstream agrees on the day.
    A start that cannot be read is passed through untouched.
    """
    out: list[dict[str, Any]] = []
    for workout in workouts if isinstance(workouts, (list, tuple)) else []:
        if not isinstance(workout, dict):
            continue
        if tz is not None:
            try:
                moment = datetime.datetime.fromisoformat(
                    str(workout.get("start_time") or "").strip().replace("Z", "+00:00"))
                if moment.tzinfo is not None:
                    workout = {**workout, "start_time": moment.astimezone(tz).isoformat()}
            except Exception:  # noqa: BLE001 - an odd timestamp keeps its own date
                pass
        out.append(workout)
    return out


def e1rm_series(workouts: Any, *, since: datetime.date | None = None
                ) -> dict[str, list[dict[str, Any]]]:
    """Best estimated 1RM per exercise per session day, oldest first.

    Epley on real sets of ``lifting_stats.MAX_E1RM_REPS`` reps or fewer. One
    point per day, so a warm-up never shows up as a dip.
    """
    best: dict[str, dict[str, dict[str, Any]]] = {}
    for workout in workouts if isinstance(workouts, (list, tuple)) else []:
        if not isinstance(workout, dict):
            continue
        date = _date(workout.get("start_time"))
        if date is None or (since is not None and date < since):
            continue
        for exercise in workout.get("exercises") or []:
            if not isinstance(exercise, dict):
                continue
            title = str(exercise.get("title") or "").strip()
            if not title:
                continue
            for item in exercise.get("sets") or []:
                if not isinstance(item, dict) or item.get("type") == "warmup":
                    continue
                weight, reps = _pos(item.get("weight_kg")), item.get("reps")
                if (weight is None or isinstance(reps, bool) or not isinstance(reps, int)
                        or not 1 <= reps <= lifting_stats.MAX_E1RM_REPS):
                    continue
                weight_lb = sw.history_weight_lb(weight)
                e1rm = round(sw.epley_e1rm_lb(weight_lb, reps), 1)
                day = best.setdefault(title, {})
                current = day.get(date.isoformat())
                if current is None or e1rm > current["e1rm_lb"]:
                    day[date.isoformat()] = {"date": date.isoformat(), "e1rm_lb": e1rm,
                                             "weight_lb": weight_lb, "reps": reps}
    return {title: [days[d] for d in sorted(days)] for title, days in best.items()}


def main_lifts(series: dict[str, list[dict[str, Any]]], *,
               limit: int = MAX_MAIN_LIFTS) -> list[dict[str, Any]]:
    """The lifts worth a trend line: compound, and done on at least two days."""
    out = []
    for title, points in series.items():
        if len(points) < 2:
            continue
        pattern = strength_visual.classify(title)
        first, latest = points[0], points[-1]
        best = max(points, key=lambda p: p["e1rm_lb"])
        change = round(latest["e1rm_lb"] - first["e1rm_lb"], 1)
        out.append({
            "exercise": title, "pattern": pattern, "compound": pattern in _COMPOUND,
            "sessions": len(points),
            "latest_e1rm_lb": latest["e1rm_lb"], "latest_date": latest["date"],
            "first_e1rm_lb": first["e1rm_lb"], "first_date": first["date"],
            "best_e1rm_lb": best["e1rm_lb"], "best_date": best["date"],
            "change_lb": change,
            "change_pct": round(change / first["e1rm_lb"] * 100, 1) if first["e1rm_lb"] else None,
            "is_estimate": True,
            "series": points,
        })
    out.sort(key=lambda r: (not r["compound"], -r["sessions"], -r["latest_e1rm_lb"],
                            r["exercise"]))
    return out[:limit]


def lift_section(workouts: Any, *, today: datetime.date, weeks: int,
                 activities: Any = None, connected: bool = True,
                 reason: Any = None, tz: Any = None) -> dict[str, Any]:
    """Weekly tonnage, estimated 1RM trends, records, balance and consistency.

    ``tz`` is the athlete's zone. When given, every date in the section is his
    local calendar day rather than Hevy's UTC one.
    """
    starts = week_starts(today, weeks)
    this_week = monday_of(today)
    logged = localise_workouts(workouts, tz)

    # ``tonnage_trend`` cuts at ``today - weeks`` and only returns weeks that
    # have volume. One extra week covers the first Monday; the rows below are
    # zero-filled so a skipped week is a visible gap.
    tonnage = {row["week_of"]: row["tonnage_lb"]
               for row in lifting_stats.tonnage_trend(logged, weeks=weeks + 1, today=today)}
    sessions: dict[str, set[str]] = {}
    sets: dict[str, int] = {}
    for workout in logged:
        date = _date(workout.get("start_time"))
        if date is None or not starts[0] <= date <= today:
            continue
        key = monday_of(date).isoformat()
        count = sum(len([s for s in (e.get("sets") or []) if isinstance(s, dict)])
                    for e in workout.get("exercises") or [] if isinstance(e, dict))
        if count:
            sessions.setdefault(key, set()).add(date.isoformat())
            sets[key] = sets.get(key, 0) + count

    garmin = _weekly(_of_sport(activities, "strength", starts, today), "strength", starts, today) \
        if isinstance(activities, (list, tuple)) else None
    weekly = []
    for index, start in enumerate(starts):
        key = start.isoformat()
        weekly.append({
            "week_of": key, "partial": start == this_week,
            "tonnage_lb": int(tonnage.get(key, 0)),
            "sessions": len(sessions.get(key, ())),
            "sets": sets.get(key, 0),
            "garmin_sessions": garmin[index]["sessions"] if garmin else None,
            "garmin_hours": garmin[index]["hours"] if garmin else None,
        })

    records = lifting_stats.exercise_records(logged)
    balance = lifting_stats.push_pull_balance(logged, days=weeks * 7, today=today)
    by_group = {("Delts" if name == "Shoulders" else name): count
                for name, count in (balance.get("sets_by_group") or {}).items()}
    push, pull = balance.get("push_sets", 0), balance.get("pull_sets", 0)
    consistency = lifting_stats.consistency(logged, weeks=weeks, today=today)
    # A week that has not had its lift yet does not break the streak; the count
    # starts from last week until this week's first session is logged.
    streak = 0
    for row in reversed(weekly):
        if row["sessions"]:
            streak += 1
        elif row["partial"]:
            continue
        else:
            break
    consistency = {**consistency, "current_week_streak": streak,
                   "streak_capped_at_weeks": weeks}

    series = e1rm_series(logged, since=starts[0])
    lifts = main_lifts(series)
    has_data = bool(records) or any(row["sets"] for row in weekly)
    full = [row for row in weekly if not row["partial"]]
    return {
        "has_data": has_data, "error": None, "sport": "lift", "weeks": weeks, "unit": "lb",
        "connected": bool(connected),
        "reason": None if connected else (str(reason) if reason else "Hevy is not connected"),
        "workouts_read": len(logged),
        "weekly": weekly,
        "totals": {
            "sessions": sum(row["sessions"] for row in weekly),
            "sets": sum(row["sets"] for row in weekly),
            "tonnage_lb": sum(row["tonnage_lb"] for row in weekly),
            "avg_tonnage_lb_per_week": (round(sum(r["tonnage_lb"] for r in full) / len(full))
                                        if full else None),
            "full_weeks": len(full),
        },
        "tonnage_trend": _trend(weekly, "tonnage_lb", unit="lb", lower_is_better=False,
                                totals=True),
        "e1rm": {"has_data": bool(lifts), "is_estimate": True, "formula": "epley",
                 "max_reps": lifting_stats.MAX_E1RM_REPS, "lifts": lifts},
        "records": records,
        "push_pull": {
            "has_data": bool(push or pull), "window_days": balance.get("window_days"),
            "push_sets": push, "pull_sets": pull,
            "pull_per_push": balance.get("pull_per_push"),
            "sets_by_group": by_group,
            "verdict": _balance_line(balance.get("pull_per_push"), push, pull),
        },
        "stale": lifting_stats.stale_exercises(records, today=today),
        "stale_after_days": lifting_stats.STALE_AFTER_DAYS,
        "consistency": consistency,
        "notes": [
            f"Estimated 1RM is the Epley formula on sets of {lifting_stats.MAX_E1RM_REPS} "
            "reps or fewer. It is not a tested max.",
            "Weights are in pounds.",
        ],
    }


# ------------------------------------------------------------------ overall block

def fitness_block(pmc: Any, *, today: datetime.date, weeks: int) -> dict[str, Any]:
    """Fitness, fatigue, form and ramp from ``fitness_trend.get_pmc``."""
    empty = {"has_data": False, "error": None, "ctl": None, "atl": None, "tsb": None,
             "ramp_7d": None, "band": None, "weekly": [], "series": [],
             "labels": {"ctl": "Fitness", "atl": "Fatigue", "tsb": "Form"}}
    if not isinstance(pmc, dict):
        return empty
    series = [p for p in pmc.get("series") or [] if isinstance(p, dict) and p.get("date")]
    if pmc.get("error") or not series:
        return {**empty, "error": pmc.get("error")}
    by_date = {str(p["date"])[:10]: p for p in series}
    weekly = []
    for start in week_starts(today, weeks):
        end = min(start + datetime.timedelta(days=6), today)
        point = by_date.get(end.isoformat())
        before = by_date.get((end - datetime.timedelta(days=7)).isoformat())
        if point is None:
            continue
        loads = [_num(by_date[d.isoformat()].get("load")) or 0.0
                 for d in (start + datetime.timedelta(days=i) for i in range(7))
                 if d.isoformat() in by_date and d <= today]
        ctl = _num(point.get("ctl"))
        weekly.append({
            "week_of": start.isoformat(), "partial": start == monday_of(today),
            "ctl": ctl, "atl": _num(point.get("atl")), "tsb": _num(point.get("tsb")),
            "ramp": (round(ctl - before["ctl"], 1)
                     if ctl is not None and before and _num(before.get("ctl")) is not None
                     else None),
            "load": round(sum(loads)),
        })
    current = pmc.get("current") if isinstance(pmc.get("current"), dict) else series[-1]
    interpretation = pmc.get("interpretation") if isinstance(pmc.get("interpretation"), dict) else {}
    return {
        **empty, "has_data": True,
        "ctl": _num(current.get("ctl")), "atl": _num(current.get("atl")),
        "tsb": _num(current.get("tsb")), "ramp_7d": _num(current.get("ramp_7d")),
        "band": interpretation.get("band"),
        "as_of": str(series[-1]["date"])[:10],
        "weekly": weekly,
        "series": [{"date": str(p["date"])[:10], "ctl": _num(p.get("ctl")),
                    "atl": _num(p.get("atl")), "tsb": _num(p.get("tsb")),
                    "load": _num(p.get("load"))} for p in series],
    }


def adherence_block(report: Any, *, available: bool = True) -> dict[str, Any]:
    """Plan adherence from ``app.compliance.report``, reduced to what Stats shows."""
    empty = {"available": bool(available), "has_data": False, "error": None, "weeks": None,
             "pct": None, "weighted_pct": None, "sessions_pct": None,
             "sessions": {"planned": None, "done": None, "partial": None, "missed": None},
             "key": {"due": None, "done": None, "hit_rate_pct": None},
             "by_week": [], "missed": [], "longest_gap_days": None, "reason": None}
    if not isinstance(report, dict):
        return empty
    if report.get("error"):
        return {**empty, "error": str(report["error"])}
    totals = report.get("totals") if isinstance(report.get("totals"), dict) else {}
    counts = totals.get("sessions") if isinstance(totals.get("sessions"), dict) else {}
    key = totals.get("key") if isinstance(totals.get("key"), dict) else {}
    done, missed = _whole(counts.get("done")), _whole(counts.get("missed"))
    judged = (done or 0) + (missed or 0)
    by_week = []
    for week in report.get("by_week") or []:
        if not isinstance(week, dict):
            continue
        week_counts = week.get("sessions") if isinstance(week.get("sessions"), dict) else {}
        by_week.append({
            "week_of": week.get("week_start"), "partial": bool(week.get("current")),
            "pct": _whole(week.get("pct")), "weighted_pct": _whole(week.get("weighted_pct")),
            "planned_min": _whole(week.get("planned_min")), "done_min": _whole(week.get("done_min")),
            "sessions_planned": _whole(week_counts.get("planned")),
            "sessions_done": _whole(week_counts.get("done")),
            "sessions_missed": _whole(week_counts.get("missed")),
        })
    has_data = bool(report.get("has_plan")) and bool(report.get("activities_ok"))
    return {
        **empty,
        "has_data": has_data,
        "reason": (None if has_data else
                   "No plan in this window." if not report.get("has_plan")
                   else "The activity list could not be read."),
        "weeks": report.get("weeks"),
        "start": report.get("start"), "end": report.get("end"),
        "pct": _whole(totals.get("pct")) if has_data else None,
        "weighted_pct": _whole(totals.get("weighted_pct")) if has_data else None,
        "sessions_pct": round(100 * (done or 0) / judged) if has_data and judged else None,
        "planned_min": _whole(totals.get("planned_min")), "done_min": _whole(totals.get("done_min")),
        "sessions": {"planned": _whole(counts.get("planned")), "done": done,
                     "partial": _whole(counts.get("partial")), "missed": missed},
        "key": {"due": _whole(key.get("due")), "done": _whole(key.get("done")),
                "hit_rate_pct": _whole(key.get("hit_rate_pct"))},
        "by_week": by_week,
        "missed": [m for m in (report.get("missed") or []) if isinstance(m, dict)][:20],
        "longest_gap_days": _whole(report.get("longest_gap_days")),
    }


def load_block(training_load: Any) -> dict[str, Any]:
    """Garmin's own acute and chronic load, shown beside the computed curves."""
    data = training_load if isinstance(training_load, dict) else {}
    acute, chronic = _num(data.get("acute_load")), _num(data.get("chronic_load"))
    ratio = _num(data.get("load_ratio"))
    return {
        "has_data": acute is not None or chronic is not None,
        "acute": round(acute) if acute is not None else None,
        "chronic": round(chronic) if chronic is not None else None,
        "ratio": round(ratio, 2) if ratio is not None else None,
        "status": data.get("acwr_status") or None,
        "as_of": data.get("as_of") or None,
        "source": "Garmin",
        "error": data.get("error") or None,
    }


def overall_block(*, activities: Any, pmc: Any, report: Any, training_load: Any,
                  compliance_available: bool, today: datetime.date,
                  weeks: int) -> dict[str, Any]:
    starts = week_starts(today, weeks)
    this_week = monday_of(today)
    per_sport = {key: _weekly(_of_sport(activities, sport, starts, today), sport, starts, today)
                 for key, sport in (("swim", "swim"), ("bike", "bike"), ("run", "run"),
                                    ("lift", "strength"))}
    weekly = []
    for index, start in enumerate(starts):
        hours = {key: rows[index]["hours"] for key, rows in per_sport.items()}
        loads = [rows[index]["load"] for rows in per_sport.values()
                 if rows[index]["load"] is not None]
        weekly.append({
            "week_of": start.isoformat(), "partial": start == this_week,
            "swim_hours": hours["swim"], "bike_hours": hours["bike"],
            "run_hours": hours["run"], "lift_hours": hours["lift"],
            "total_hours": round(sum(hours.values()), 2),
            "sessions": sum(rows[index]["sessions"] for rows in per_sport.values()),
            "load": round(sum(loads)) if loads else None,
        })
    fitness = fitness_block(pmc, today=today, weeks=weeks)
    adherence = adherence_block(report, available=compliance_available)
    return {
        "has_data": bool(fitness["has_data"] or adherence["has_data"]
                         or any(row["sessions"] for row in weekly)),
        "fitness": fitness,
        "ramp": {"has_data": fitness["ramp_7d"] is not None, "ctl_per_week": fitness["ramp_7d"],
                 "unit": "ctl_points_per_week"},
        "adherence": adherence,
        "load": load_block(training_load),
        "weekly": weekly,
        "hours_trend": _trend(weekly, "total_hours", unit="hours", lower_is_better=False,
                              totals=True),
    }


# ------------------------------------------------------------------ assembly

def _guard(name: str, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Build one section; a bug in it costs that section, not the response."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        return {"has_data": False, "error": f"{type(exc).__name__}: {exc}",
                "sport": name, "weekly": []}


def build(*, today: datetime.date, weeks: int, activities: Any = None, markers: Any = None,
          zones: Any = None, targets: Any = None, pmc: Any = None, training_load: Any = None,
          workouts: Any = None, hevy_connected: bool = True, hevy_reason: Any = None,
          report: Any = None, compliance_available: bool = False,
          errors: dict[str, Any] | None = None, tz: Any = None) -> dict[str, Any]:
    """The whole ``/api/stats/sports`` payload from already-fetched inputs.

    ``errors`` maps a source name to why it could not be read. A sport section
    whose source failed says so in its own ``error`` and keeps its shape.
    """
    weeks = clamp_weeks(weeks)
    errors = {k: v for k, v in (errors or {}).items() if v}
    starts = week_starts(today, weeks)

    def sport(name: str, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        section = _guard(name, fn)
        if errors.get("activities") and not section.get("error"):
            section["error"] = errors["activities"]
        return section

    swim = sport("swim", lambda: swim_section(activities, today=today, weeks=weeks,
                                               targets=targets))
    bike = sport("bike", lambda: bike_section(activities, today=today, weeks=weeks,
                                               markers=markers, zones=zones, targets=targets))
    run = sport("run", lambda: run_section(activities, today=today, weeks=weeks,
                                            markers=markers, zones=zones, targets=targets))
    lift = _guard("lift", lambda: lift_section(workouts, today=today, weeks=weeks,
                                               activities=activities, connected=hevy_connected,
                                               reason=hevy_reason, tz=tz))
    if errors.get("hevy") and not lift.get("error"):
        lift["error"] = errors["hevy"]
    overall = _guard("overall", lambda: overall_block(
        activities=activities, pmc=pmc, report=report, training_load=training_load,
        compliance_available=compliance_available, today=today, weeks=weeks))
    if isinstance(overall.get("fitness"), dict) and errors.get("pmc") \
            and not overall["fitness"].get("error"):
        overall["fitness"]["error"] = errors["pmc"]
    if isinstance(overall.get("adherence"), dict) and errors.get("compliance") \
            and not overall["adherence"].get("error"):
        overall["adherence"]["error"] = errors["compliance"]
    return {
        "generated_for": today.isoformat(),
        "weeks": weeks,
        "week_starts": [d.isoformat() for d in starts],
        "units": {"distance": "km", "swim_distance": "m", "swim_pace": "sec_per_100m",
                  "run_pace": "sec_per_km", "bike_speed": "kmh", "power": "watts",
                  "lift": "lb", "duration": "hours"},
        "overall": overall, "swim": swim, "bike": bike, "run": run, "lift": lift,
        "sources": {name: {"ok": name not in errors, "error": errors.get(name)}
                    for name in ("activities", "markers", "zones", "pmc", "training_load",
                                 "hevy", "compliance")},
    }


# ------------------------------------------------------------------ live reads

def _read_activities(days: int, today: datetime.date) -> dict[str, Any]:
    return fetch_activities(days, today=today)


def _read_markers() -> dict[str, Any]:
    from . import garmin_source
    return garmin_source.get_fitness_markers()


def _read_zones() -> dict[str, Any]:
    from . import zones
    return zones.get()


def _read_pmc(days: int) -> dict[str, Any]:
    from . import fitness_trend
    return fitness_trend.get_pmc(days)


def _read_training_load() -> dict[str, Any]:
    from . import garmin_source
    return garmin_source.get_training_load()


def _read_hevy() -> dict[str, Any]:
    from . import hevy_connector
    state = hevy_connector.status()
    connected = bool(state.get("connected"))
    return {"connected": connected, "reason": state.get("reason"),
            "workouts": hevy_connector.all_workouts() if connected else []}


def _read_targets() -> dict[str, Any]:
    from . import coaching_contract
    targets = coaching_contract.event_context().get("pacing_targets")
    return targets if isinstance(targets, dict) else {}


def _local_tz() -> Any:
    try:
        from . import config
        return config.local_tz()
    except Exception:  # noqa: BLE001 - UTC dates are still dates
        return None


def _read_compliance(weeks: int, today: datetime.date,
                     load: dict[str, Any] | None) -> tuple[Any, bool]:
    """``(report, available)``. The module is optional: absent means no block."""
    try:
        module = importlib.import_module("app.compliance")
    except Exception:  # noqa: BLE001 - not built yet, or broken on import
        return None, False
    report = getattr(module, "report", None)
    if not callable(report):
        return None, False
    # The report covers ``span`` full weeks plus this one, so ``weeks - 1`` lines
    # it up with the activity window read here. Asking for more would reach
    # past that window and the report would, correctly, refuse to judge it.
    span = max(1, min(weeks - 1, int(getattr(module, "MAX_WEEKS", weeks) or weeks)))
    if load is not None:
        return report(span, today, load=load), True
    return report(span, today), True


def collect(weeks: Any = DEFAULT_WEEKS, *, today: datetime.date | None = None) -> dict[str, Any]:
    """Read every source, each isolated from the others, and build the payload."""
    from . import config
    weeks = clamp_weeks(weeks)
    today = today or config.local_today()
    days = (today - week_starts(today, weeks)[0]).days + 1
    jobs: dict[str, Callable[[], Any]] = {
        "activities": lambda: _read_activities(days, today),
        "markers": _read_markers,
        "zones": _read_zones,
        "pmc": lambda: _read_pmc(days + 7),
        "training_load": _read_training_load,
        "hevy": _read_hevy,
    }
    values: dict[str, Any] = {}
    errors: dict[str, Any] = {}

    def run(name: str) -> None:
        try:
            values[name] = jobs[name]()
        except Exception as exc:  # noqa: BLE001 - one source down is one section down
            values[name] = None
            errors[name] = f"{type(exc).__name__}: {exc}"

    with ThreadPoolExecutor(max_workers=len(jobs), thread_name_prefix="sport-stats") as pool:
        list(pool.map(run, list(jobs)))

    load = values.get("activities") if isinstance(values.get("activities"), dict) else None
    try:
        targets = _read_targets()
    except Exception:  # noqa: BLE001 - goals are a reference line, not a dependency
        targets = {}
    try:
        report, available = _read_compliance(weeks, today, load)
    except Exception as exc:  # noqa: BLE001
        report, available = None, True
        errors["compliance"] = f"{type(exc).__name__}: {exc}"
    hevy = values.get("hevy") if isinstance(values.get("hevy"), dict) else {}
    payload = build(
        today=today, weeks=weeks,
        activities=load.get("activities") if load else None,
        markers=values.get("markers"), zones=values.get("zones"), targets=targets,
        pmc=values.get("pmc"), training_load=values.get("training_load"),
        workouts=hevy.get("workouts"), hevy_connected=bool(hevy.get("connected")),
        hevy_reason=hevy.get("reason"), report=report, compliance_available=available,
        errors=errors, tz=_local_tz(),
    )
    payload["activities_truncated"] = bool(load and load.get("truncated"))
    return payload


def get(weeks: Any = DEFAULT_WEEKS, *, refresh: bool = False) -> dict[str, Any]:
    """``collect`` behind a two-minute cache, so a tab switch costs nothing."""
    weeks = clamp_weeks(weeks)
    now = time.monotonic()
    if not refresh:
        with _CACHE_LOCK:
            cached = _CACHE.get(weeks)
            if cached and now - cached[0] < _CACHE_TTL_S:
                return cached[1]
    payload = collect(weeks)
    # A response with a failed source is not kept: the next request retries it.
    if all(source["ok"] for source in payload["sources"].values()):
        with _CACHE_LOCK:
            _CACHE[weeks] = (time.monotonic(), payload)
    return payload


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()
