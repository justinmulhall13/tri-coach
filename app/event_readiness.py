"""Preparedness for whatever event is actually active.

Two models live here, and the active event profile picks between them.

* A 70.3 is scored by :func:`readiness_v2`: four parts (plan adherence, leg
  capability against the goal splits, fitness trajectory and durability), each
  judged against where this block should be TODAY rather than against race
  day, each returned with its own score and a plain sentence. Freshness is not
  part of it; that is the daily readiness ring.
* Every other event (the T100, a marathon, any run-only race) keeps the
  volume model below: 14-day volume against the event's own distances, load
  balance, recovery, and a long run that caps a run-only race.

The scoring functions are pure. :func:`live` is the one place that reads the
plan and Garmin.
"""
from __future__ import annotations

import datetime
import math
import re
import threading
import time
from typing import Any

# Weekly running volume an amateur needs to arrive prepared, as a multiple of
# race distance, anchored at real race distances. The multiple FALLS as the race
# gets longer: a 5K runner covers many times race distance every week, while a
# marathoner covers well under two. A single flat multiple is what produced
# "93, race ready" off 21 km a week for a marathon.
_WEEKLY_RUN_ANCHORS = ((5.0, 6.0), (10.0, 4.0), (21.1, 2.4), (42.2, 1.55))

# The long run an amateur needs, as a fraction of race distance. Short races
# demand a long run LONGER than the race; a marathon long run is capped well
# below it because the cost of a 42 km training run outweighs the benefit.
_LONG_RUN_ANCHORS = ((5.0, 2.0), (10.0, 1.3), (21.1, 0.85), (42.2, 0.75))

# Swim and bike keep a simple fortnightly multiple in the volume model: neither
# has the long-run equivalent that decides a running race.
VOLUME_MULTIPLE = {"swim": 4.0, "bike": 2.2}

# How much each discipline counts toward the volume model's score. These were
# tuned for the T100 and the marathon block, where the run decided the day.
# They say nothing about which leg is weakest in a 70.3: that profile is scored
# by ``readiness_v2`` below, which finds the limiter from the data instead.
DISCIPLINE_WEIGHT = {"swim": 0.18, "bike": 0.22, "run": 0.34}

# Weeks of history searched for the longest run.
LONG_RUN_WINDOW_DAYS = 42

# Ceiling applied when the long run cannot be verified at all. High enough
# to reflect real volume, low enough never to read as "race ready".
UNVERIFIED_CEILING = 70


def _interpolate(anchors: tuple[tuple[float, float], ...], race_km: float) -> float:
    """Linear interpolation between anchors, flat outside their range."""
    if race_km <= anchors[0][0]:
        return anchors[0][1]
    if race_km >= anchors[-1][0]:
        return anchors[-1][1]
    for (x0, y0), (x1, y1) in zip(anchors, anchors[1:]):
        if x0 <= race_km <= x1:
            span = (x1 - x0) or 1.0
            return y0 + (y1 - y0) * ((race_km - x0) / span)
    return anchors[-1][1]


def weekly_run_target_km(race_km: float) -> float:
    """Weekly running volume this race distance asks for."""
    return float(race_km) * _interpolate(_WEEKLY_RUN_ANCHORS, float(race_km))


def long_run_target_km(race_km: float) -> float:
    """The long run that actually decides whether the distance is survivable."""
    return float(race_km) * _interpolate(_LONG_RUN_ANCHORS, float(race_km))


LOAD_WEIGHT = 0.16
RECOVERY_WEIGHT = 0.10

_DISTANCE_KEYS = {
    "swim": ("swim_km", "swim"),
    "bike": ("bike_km", "bike", "cycle_km", "ride_km"),
    "run": ("run_km", "run"),
}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number > 0 else None


def _distance(value: Any) -> float | None:
    """A race distance in km. A profile saved from a chat turn can hold its
    distances as text ("1.9", "90 km"); the rest of the app reads those, so
    this does too. Reading only real numbers is what left a 70.3 with no
    distances, and so with no components at all."""
    if isinstance(value, str):
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(?:km)?\s*", value, re.I)
        value = float(match.group(1)) if match else None
    return _number(value)


def race_distances(profile: Any) -> dict[str, float]:
    """Per-discipline race distance in km, from the active event profile."""
    distances = {}
    source = {}
    if isinstance(profile, dict):
        for key in ("distances", "disciplines_and_distances"):
            candidate = profile.get(key)
            if isinstance(candidate, dict) and candidate:
                source = candidate
                break
    for discipline, keys in _DISTANCE_KEYS.items():
        for key in keys:
            value = _distance(source.get(key))
            if value is not None:
                distances[discipline] = value
                break
    return distances


def event_label(profile: Any) -> str:
    """What to call this ring, derived from the event rather than hardcoded.

    Prefers a recognisable race shape ("Marathon", "Half marathon", "70.3")
    over the full event name, because the ring has room for two words.
    """
    if not isinstance(profile, dict):
        return "Race"
    name = str(profile.get("event_name") or profile.get("event") or "").strip()
    mode = str(profile.get("mode") or "").strip()
    run_km = race_distances(profile).get("run")

    haystack = f"{name} {mode}".lower()
    for pattern, label in (
        (r"\b70\.?3\b|half[- ]?iron", "70.3"),
        (r"\bironman\b|\b140\.?6\b|full distance", "Ironman"),
        (r"\bt100\b", "T100"),
        (r"half[- ]?marathon", "Half marathon"),
        (r"\bmarathon\b", "Marathon"),
        (r"\bultra\b", "Ultra"),
        (r"\b10\s?k\b", "10K"),
        (r"\b5\s?k\b", "5K"),
    ):
        if re.search(pattern, haystack):
            return label
    if run_km is not None and not race_distances(profile).get("bike"):
        # A run-only event is named by its distance when nothing else says so.
        for distance, label in ((42.0, "Marathon"), (21.0, "Half marathon"),
                                (10.0, "10K"), (5.0, "5K")):
            if abs(run_km - distance) <= 1.0:
                return label
        return f"{run_km:g} km"
    if mode:
        return mode.title()
    return name.split(",")[0][:18] or "Race"


def longest_run_km(activities: Any) -> float | None:
    """The longest single run on record, or ``None`` when nothing is known."""
    if not isinstance(activities, (list, tuple)):
        return None
    best = None
    for activity in activities:
        if (not isinstance(activity, dict)
                or str(activity.get("sport") or "").casefold() not in {"run", "running"}):
            continue
        km = _number(activity.get("km"))
        if km is None:
            continue
        best = km if best is None else max(best, km)
    return best


def readiness(*, load14: Any, training_load: Any, readiness_score: Any,
              days_left: Any, profile: Any, activities: Any = None,
              plan_sessions: Any = None, pmc: Any = None, zones: Any = None,
              half_prediction_s: Any = None, today: Any = None,
              activities_ok: bool | None = None,
              activities_known_from: Any = None) -> dict[str, Any]:
    """0-100 preparedness against the active event's own demands.

    A 70.3 profile is scored by :func:`readiness_v2`, which uses the extra
    keyword inputs (plan, fitness chart, zones, race prediction). Callers that
    pass only the original arguments still get a v2 result for a 70.3; the
    parts they gave no data for say so instead of being guessed.

    For every other event ``activities`` supplies the longest run, which for a
    running race is the single most informative number there is. Weekly volume
    accumulated in short pieces does not make a marathon survivable, so for a
    run-only event the long run also CAPS the score rather than merely
    contributing to it.
    """
    distances = race_distances(profile)
    if not distances:
        # ``components`` is always an object, never null: the ring and its
        # sheet both index into it.
        return {"available": False, "components": {},
                "reason": "the active event profile has no usable race distances"}
    if is_half_iron(profile):
        return readiness_v2(profile=profile, days_left=days_left, today=today,
                            activities=activities, activities_ok=activities_ok,
                            activities_known_from=activities_known_from,
                            plan_sessions=plan_sessions, pmc=pmc, zones=zones,
                            half_prediction_s=half_prediction_s)

    by_sport = (load14 or {}).get("by_sport") if isinstance(load14, dict) else None
    by_sport = by_sport if isinstance(by_sport, dict) else {}

    components: dict[str, Any] = {}
    coverage: dict[str, float] = {}
    for discipline, race_km in distances.items():
        if discipline == "run":
            target = weekly_run_target_km(race_km) * 2.0
        else:
            target = race_km * VOLUME_MULTIPLE.get(discipline, 1.0)
        bucket = by_sport.get(discipline)
        actual = _number(bucket.get("km")) if isinstance(bucket, dict) else None
        actual = actual or 0.0
        ratio = min(1.0, actual / target) if target > 0 else 0.0
        coverage[discipline] = ratio
        components[discipline] = {
            "pct": round(ratio * 100), "km_14d": round(float(actual), 1),
            "target": round(target, 1), "race_km": race_km,
        }

    acwr = (training_load or {}).get("load_ratio") if isinstance(training_load, dict) else None
    if (isinstance(acwr, (int, float)) and not isinstance(acwr, bool)
            and math.isfinite(float(acwr))):
        acwr = float(acwr)
        load_c = 1.0 if 0.8 <= acwr <= 1.3 else 0.7
    else:
        load_c = 0.5
    components["load_balance"] = {"pct": round(load_c * 100), "acwr": acwr}

    score_value = readiness_score if isinstance(readiness_score, (int, float)) \
        and not isinstance(readiness_score, bool) and math.isfinite(float(readiness_score)) else 50
    recovery_c = min(1.0, max(0.0, score_value / 100))

    # Weights are renormalised over the disciplines this event actually has, so
    # a run-only race is not permanently capped by absent swim and bike volume.
    weights = {d: DISCIPLINE_WEIGHT.get(d, 0.2) for d in coverage}
    discipline_total = sum(weights.values()) or 1.0
    volume_share = 1.0 - LOAD_WEIGHT - RECOVERY_WEIGHT
    volume_score = sum(
        (weights[d] / discipline_total) * volume_share * coverage[d] for d in coverage
    )
    score = round(100 * (volume_score + LOAD_WEIGHT * load_c + RECOVERY_WEIGHT * recovery_c))

    # The long run, for events that involve running.
    long_run_note = None
    capped_by = None
    run_km = distances.get("run")
    longest = longest_run_km(activities)
    if run_km:
        required = long_run_target_km(run_km)
        if longest is None:
            components["long_run"] = {
                "pct": None, "longest_km": None, "target": round(required, 1),
                "note": "No run history available, so the long run is unknown.",
            }
            # Absent evidence is not evidence of readiness. Without a known long
            # run there is no basis for calling a run-only athlete race ready.
            if not distances.get("bike") and not distances.get("swim") \
                    and score > UNVERIFIED_CEILING:
                capped_by = "long_run_unknown"
                long_run_note = (
                    f"Held to {UNVERIFIED_CEILING}: no run history is available, so the "
                    f"long run that decides this distance is unknown."
                )
                score = UNVERIFIED_CEILING
        else:
            long_ratio = min(1.0, longest / required) if required > 0 else 0.0
            components["long_run"] = {
                "pct": round(long_ratio * 100), "longest_km": round(longest, 1),
                "target": round(required, 1),
            }
            run_only = not distances.get("bike") and not distances.get("swim")
            if run_only:
                # Volume in short pieces does not make a marathon survivable.
                # An 18 km longest run against a 32 km requirement is not a
                # 90%-ready athlete however many easy kilometres surround it.
                ceiling = round(100 * long_ratio)
                if ceiling < score:
                    capped_by = "long_run"
                    long_run_note = (
                        f"Held to {ceiling} by the long run: {longest:.1f} km against "
                        f"the {required:.0f} km this distance asks for."
                    )
                    score = ceiling

    # Only name a limiter when one exists. With every discipline at or above
    # target the ring used to read "98, Swim is behind".
    lowest = min(coverage.items(), key=lambda item: item[1])[0] if coverage else None
    if lowest is not None and coverage[lowest] >= 1.0:
        lowest = None
    # The limiter sentence is the most useful line on the readiness sheet, and it
    # was previously produced ONLY when the long run capped the score — so it went
    # missing exactly when the score was worst and the athlete most needed to know
    # which number was holding it down. Fall back to the thinnest volume bucket.
    if long_run_note is None and lowest and components.get(lowest):
        block = components[lowest]
        long_run_note = (
            f"{lowest.title()} volume is what is holding this down: "
            f"{block['km_14d']:g} km in 14 days against {block['target']:g} km."
        )

    return {
        "available": True,
        "score": score,
        "capped_by": capped_by,
        "limiter_note": long_run_note,
        "label": ("Race ready" if score >= 85 else "On track" if score >= 65 else
                  "Behind" if score >= 40 else "Way behind"),
        "event_label": event_label(profile),
        "days_left": days_left if isinstance(days_left, int) and not isinstance(days_left, bool) else None,
        "components": components,
        "lowest_volume_bucket": lowest,
        "basis": "14-day volume against this event's own race distances",
    }


# =========================================================================
# 70.3 readiness, version 2
# =========================================================================

# Nominal share of the score. Renormalised over the parts that have data, so a
# missing Garmin read lowers confidence, not the number.
V2_WEIGHTS = {"adherence": 0.30, "capability": 0.25, "fitness": 0.20, "durability": 0.25}
V2_ORDER = ("adherence", "durability", "capability", "fitness")
V2_LABELS = {"adherence": "Plan adherence", "capability": "Goal pace",
             "fitness": "Fitness trend", "durability": "Durability"}

ADHERENCE_WEEKS = 4
# Below this share of the weight with data, the score is held to
# ``UNVERIFIED_CEILING`` rather than read off one or two parts.
MIN_COVERAGE = 0.5
# A goal leg with no evidence is not a leg on pace. While one is unmeasured the
# score stays just under the "On track" line, so the label cannot claim the
# goal is in hand on the strength of the legs that happen to have data.
UNMEASURED_LEG_CEILING = 84
DURABILITY_WINDOW_DAYS = LONG_RUN_WINDOW_DAYS      # six weeks

# How far off goal pace a leg may be at each point in the block and still be
# on schedule. Pace comes late: base is for volume, the specific block is for
# race pace. A leg this far off or closer scores 100.
PACE_ALLOWANCE = {"recovery": 0.12, "base": 0.10, "build": 0.06, "specific": 0.03,
                  "peak": 0.0, "taper": 0.0, "race": 0.0}
# Beyond the allowance the leg score falls to zero over this much extra gap.
PACE_FALLOFF = 0.20

# A fresh half marathon is faster than the same distance off a 90 km ride, and
# threshold pace is faster again. These are the cushions the evidence must
# show before the run leg counts as on goal pace. They are model constants,
# stated in the leg's sentence, not measurements.
FRESH_HALF_CUSHION = 0.05
THRESHOLD_CUSHION = 0.08

# Weekly change in fitness (the 42-day load average, points per week) each
# phase is looking for. Recovery is deliberately not scored.
FITNESS_RAMP = {"base": (1.0, 6.0), "build": (1.0, 6.0), "specific": (0.0, 5.0),
                "peak": (-3.0, 3.0), "taper": (-10.0, 0.0), "race": (-10.0, 0.0)}

# The six-week window reaches back into shorter weeks and recovery weeks, so
# the longest session is held to a little under this week's planned long one.
DURABILITY_LENIENCY = 0.85

_HALF_KM = 21.0975


def _local_today() -> datetime.date:
    """The athlete's local date (the server clock is UTC)."""
    try:
        from . import config
        return config.local_today()
    except Exception:  # noqa: BLE001
        return datetime.date.today()


def is_half_iron(profile: Any) -> bool:
    """True for a 70.3: by name, or by a 1.9 / 90 / 21.1 shaped course."""
    if not isinstance(profile, dict):
        return False
    if event_label(profile) == "70.3":
        return True
    distances = race_distances(profile)
    swim, bike, run = distances.get("swim"), distances.get("bike"), distances.get("run")
    return bool(swim and bike and run
                and 1.5 <= swim <= 2.2 and 85.0 <= bike <= 95.0 and 20.0 <= run <= 22.0)


# ----------------------------------------------------------------- parsing

def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _clock_parts(text: Any) -> list[int] | None:
    match = re.fullmatch(r"\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*", str(text or ""))
    if not match:
        return None
    return [int(group) for group in match.groups() if group is not None]


def _split_minutes(text: Any) -> float | None:
    """A leg split written h:mm (or h:mm:ss), in minutes."""
    parts = _clock_parts(text)
    if not parts:
        return None
    minutes = parts[0] * 60 + parts[1] + (parts[2] / 60 if len(parts) == 3 else 0)
    return float(minutes) if minutes > 0 else None


def _pace_seconds(text: Any) -> float | None:
    """A pace written m:ss, in seconds."""
    parts = _clock_parts(str(text or "").split("/")[0])
    if not parts or len(parts) != 2:
        return None
    seconds = parts[0] * 60 + parts[1]
    return float(seconds) if seconds > 0 else None


def _fmt_pace(seconds: float) -> str:
    whole = int(round(seconds))
    return f"{whole // 60}:{whole % 60:02d}"


def _fmt_minutes(minutes: float) -> str:
    whole = int(round(minutes))
    if whole < 60:
        return f"{whole} min"
    return f"{whole // 60} h {whole % 60:02d}"


def _as_date(value: Any) -> datetime.date | None:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def goal_demands(profile: Any) -> dict[str, Any]:
    """What the athlete's own goal asks of each leg. Nothing is invented:
    a leg with no stated split or pace simply has no demand."""
    profile = profile if isinstance(profile, dict) else {}
    distances = race_distances(profile)
    goal = profile.get("goal") if isinstance(profile.get("goal"), dict) else {}
    split = goal.get("split") if isinstance(goal.get("split"), dict) else {}
    split = {str(k).strip().lower(): v for k, v in split.items()}
    targets = profile.get("pacing_targets")
    targets = targets if isinstance(targets, dict) else {}
    out: dict[str, Any] = {}

    swim_min = _split_minutes(split.get("swim"))
    swim_pace = _pace_seconds(targets.get("swim_goal_per_100m"))
    if swim_pace is None and swim_min and distances.get("swim"):
        swim_pace = swim_min * 60 / (distances["swim"] * 10)
    if swim_pace:
        out["swim"] = {"pace_s_per_100m": round(swim_pace, 1), "split_min": swim_min,
                       "split": split.get("swim")}

    bike_min = _split_minutes(split.get("bike"))
    if bike_min and distances.get("bike"):
        out["bike"] = {"speed_kmh": round(distances["bike"] / (bike_min / 60), 1),
                       "split_min": bike_min, "split": split.get("bike")}

    run_min = _split_minutes(split.get("run"))
    run_pace = _pace_seconds(targets.get("run_goal_min_per_km"))
    if run_pace is None and run_min and distances.get("run"):
        run_pace = run_min * 60 / distances["run"]
    if run_pace:
        out["run"] = {"pace_s_per_km": round(run_pace, 1), "split_min": run_min,
                      "split": split.get("run")}
    return out


def block_position(profile: Any, today: datetime.date) -> dict[str, Any]:
    """Phase and whole weeks to race, counted back from race week exactly as
    the 70.3 plan builder counts them."""
    profile = profile if isinstance(profile, dict) else {}
    race = _as_date(profile.get("date") or profile.get("event_date"))
    if race is None:
        return {"phase": None, "weeks_out": None}
    if today == race:
        return {"phase": "race", "weeks_out": 0}
    if today > race:
        return {"phase": "post-race", "weeks_out": 0}
    sunday = today + datetime.timedelta(days=(6 - today.weekday()) % 7)
    race_sunday = race + datetime.timedelta(days=(6 - race.weekday()) % 7)
    weeks = max(0, (race_sunday - sunday).days // 7)
    recovery_until = _as_date(profile.get("recovery_until"))
    if recovery_until and today <= recovery_until:
        phase = "recovery"
    elif weeks <= 1:
        phase = "taper"
    elif weeks == 2:
        phase = "peak"
    elif weeks <= 8:
        phase = "specific"
    elif weeks <= 16:
        phase = "build"
    else:
        phase = "base"
    return {"phase": phase, "weeks_out": weeks}


def _ramp(n: int, n_far: int, n_near: int, far: float, near: float) -> float:
    if n_far == n_near:
        return near
    t = max(0.0, min(1.0, (n_far - n) / (n_far - n_near)))
    return far + (near - far) * t


def durability_targets(phase: str | None, weeks_out: int | None,
                       distances: dict[str, float]) -> dict[str, float]:
    """Longest swim (km), ride (min), run (km) and run off the bike (min) this
    point in the block asks for. Mirrors the progression the 70.3 plan builder
    writes, scaled to the race's own distances. Empty in recovery."""
    if phase in (None, "recovery", "post-race") or weeks_out is None:
        return {}
    n = int(weeks_out)
    swim_km = distances.get("swim") or 1.9
    bike_scale = (distances.get("bike") or 90.0) / 90.0
    run_scale = (distances.get("run") or 21.1) / 21.1
    if phase == "base":
        ride, run, swim, brick = (_ramp(n, 30, 17, 90, 165), _ramp(n, 30, 17, 10, 16),
                                  _ramp(n, 30, 17, 0.7, 1.0), None)
    elif phase == "build":
        ride, run, swim, brick = (_ramp(n, 16, 9, 165, 210), _ramp(n, 16, 9, 16, 18),
                                  _ramp(n, 16, 9, 1.0, 1.2), _ramp(n, 16, 9, 10, 20))
    elif phase == "specific":
        ride, run, swim, brick = (_ramp(n, 8, 3, 210, 240), _ramp(n, 8, 3, 18, 20),
                                  1.2, _ramp(n, 8, 3, 20, 30))
    else:   # peak, taper, race week: the long work is already behind
        ride, run, swim, brick = 240.0, 20.0, 1.2, 30.0
    targets = {
        "swim_km": round(swim * swim_km * DURABILITY_LENIENCY, 2),
        "ride_min": round(ride * bike_scale * DURABILITY_LENIENCY),
        "run_km": round(run * run_scale * DURABILITY_LENIENCY, 1),
    }
    if brick is not None:
        targets["brick_run_min"] = round(brick * DURABILITY_LENIENCY)
    return targets


# ------------------------------------------------------------- the evidence

def _recent(activities: Any, today: datetime.date, days: int) -> list[dict[str, Any]]:
    if not isinstance(activities, (list, tuple)):
        return []
    cutoff = (today - datetime.timedelta(days=days)).isoformat()
    out = []
    for row in activities:
        if not isinstance(row, dict):
            continue
        date = str(row.get("date") or "")[:10]
        if cutoff <= date <= today.isoformat():
            out.append(row)
    return out


def _sport(row: dict[str, Any]) -> str:
    return str(row.get("sport") or "").casefold()


def _is_indoor_ride(row: dict[str, Any]) -> bool:
    text = f"{row.get('type_key') or ''} {row.get('name') or ''}".casefold()
    return any(word in text for word in ("indoor", "virtual", "peloton", "trainer", "spin"))


def _clock(value: Any) -> datetime.datetime | None:
    try:
        return datetime.datetime.fromisoformat(str(value or "").replace(" ", "T")[:19])
    except ValueError:
        return None


def longest_efforts(activities: Any, today: datetime.date,
                    days: int = DURABILITY_WINDOW_DAYS) -> dict[str, float | None]:
    """Longest swim (km), ride (min), run (km) and run off the bike (min)."""
    rows = _recent(activities, today, days)
    best: dict[str, float | None] = {"swim_km": None, "ride_min": None, "run_km": None,
                                     "brick_run_min": None}

    def keep(key: str, value: float | None) -> None:
        if value is not None and value > 0 and (best[key] is None or value > best[key]):
            best[key] = value

    rides: list[dict[str, Any]] = []
    runs: list[dict[str, Any]] = []
    for row in rows:
        sport = _sport(row)
        minutes = _number(row.get("minutes"))
        km = _number(row.get("km"))
        if sport == "swim":
            keep("swim_km", km)
        elif sport == "bike":
            keep("ride_min", minutes)
            rides.append(row)
        elif sport == "run":
            keep("run_km", km)
            runs.append(row)
    # A brick is a run that starts straight off a ride: two legs of the same
    # multisport recording, or a run begun within half an hour of the ride.
    for run in runs:
        run_min = _number(run.get("minutes"))
        if run_min is None:
            continue
        for ride in rides:
            if ride.get("date") != run.get("date"):
                continue
            parent = run.get("multisport_parent")
            if parent is not None and parent == ride.get("multisport_parent"):
                keep("brick_run_min", run_min)
                break
            ride_end = _clock(ride.get("activity_end_local"))
            run_start = _clock(run.get("start_local"))
            if ride_end and run_start and \
                    datetime.timedelta(0) <= run_start - ride_end <= datetime.timedelta(minutes=30):
                keep("brick_run_min", run_min)
                break
    return best


def _pace_score(gap: float, phase: str | None) -> int:
    """0-100 from how far a leg is off goal pace, given the phase allowance."""
    allowance = PACE_ALLOWANCE.get(phase or "", 0.06)
    if gap <= allowance:
        return 100
    return max(0, round(100 * (1 - (gap - allowance) / PACE_FALLOFF)))


def _swim_leg(demand: dict[str, Any] | None, rows: list[dict[str, Any]],
              phase: str | None) -> dict[str, Any]:
    leg: dict[str, Any] = {"leg": "swim", "has_data": False, "score": None,
                           "goal": None, "current": None, "gap_pct": None}
    if not demand:
        leg["sentence"] = "Swim: no goal pace is set."
        return leg
    goal = demand["pace_s_per_100m"]
    leg["goal"] = f"{_fmt_pace(goal)}/100 m"
    leg["goal_s_per_100m"] = goal
    paces = []
    for row in rows:
        km, minutes = _number(row.get("km")), _number(row.get("minutes"))
        if _sport(row) != "swim" or not km or not minutes or km < 1.0:
            continue
        pace = minutes * 60 / (km * 10)
        if 60 <= pace <= 300:
            paces.append(pace)
    if not paces:
        leg["sentence"] = ("Swim: not enough data. No swim of 1 km or more in the "
                           "last six weeks.")
        return leg
    best = min(paces)
    gap = (best - goal) / goal
    leg.update({"has_data": True, "score": _pace_score(gap, phase),
                "current": f"{_fmt_pace(best)}/100 m", "current_s_per_100m": round(best, 1),
                "gap_pct": round(gap * 100, 1), "swims_counted": len(paces)})
    leg["sentence"] = (f"Swim: best recent swim averaged {_fmt_pace(best)} per 100 m with "
                       f"rests included. The goal needs {_fmt_pace(goal)}.")
    return leg


def _bike_leg(demand: dict[str, Any] | None, rows: list[dict[str, Any]],
              phase: str | None, ftp_w: float | None) -> dict[str, Any]:
    leg: dict[str, Any] = {"leg": "bike", "has_data": False, "score": None,
                           "goal": None, "current": None, "gap_pct": None,
                           "ftp_w": round(ftp_w) if ftp_w else None}
    rides = [r for r in rows if _sport(r) == "bike"]
    longest = max((_number(r.get("minutes")) or 0.0 for r in rides), default=0.0)
    leg["longest_ride_min"] = round(longest) if longest else None
    if not demand:
        leg["sentence"] = "Bike: no goal split is set."
        return leg
    goal = demand["speed_kmh"]
    leg["goal"] = f"{goal:g} km/h"
    leg["goal_kmh"] = goal
    leg["split_min"] = demand.get("split_min")
    speeds = []
    for row in rides:
        km, minutes = _number(row.get("km")), _number(row.get("minutes"))
        if not km or not minutes or minutes < 60 or _is_indoor_ride(row):
            continue
        speed = km / (minutes / 60)
        if 12 <= speed <= 60:
            speeds.append(speed)
    if not speeds:
        known = []
        if ftp_w:
            known.append(f"FTP is {round(ftp_w)} W.")
        if longest:
            known.append(f"Longest ride is {_fmt_minutes(longest)}.")
        leg["sentence"] = ("Bike: not enough data. No outdoor ride of an hour or more in "
                           f"the last six weeks, so speed against the {goal:g} km/h the "
                           f"{demand.get('split') or 'goal'} split needs is unknown."
                           + "".join(f" {fact}" for fact in known))
        return leg
    best = max(speeds)
    gap = (goal - best) / goal
    leg.update({"has_data": True, "score": _pace_score(gap, phase),
                "current": f"{best:.1f} km/h", "current_kmh": round(best, 1),
                "gap_pct": round(gap * 100, 1), "rides_counted": len(speeds)})
    leg["sentence"] = (f"Bike: best recent outdoor ride averaged {best:.1f} km/h. "
                       f"The {demand.get('split') or 'goal'} split needs {goal:g}.")
    return leg


def _run_leg(demand: dict[str, Any] | None, phase: str | None,
             half_prediction_s: float | None, threshold_s_per_km: float | None
             ) -> dict[str, Any]:
    leg: dict[str, Any] = {"leg": "run", "has_data": False, "score": None,
                           "goal": None, "current": None, "gap_pct": None}
    if not demand:
        leg["sentence"] = "Run: no goal pace is set."
        return leg
    goal = demand["pace_s_per_km"]
    leg["goal"] = f"{_fmt_pace(goal)}/km"
    leg["goal_s_per_km"] = goal
    if half_prediction_s and 3000 <= half_prediction_s <= 14400:
        pace = half_prediction_s / _HALF_KM
        gap = (pace - goal) / goal + FRESH_HALF_CUSHION
        whole = int(round(half_prediction_s / 60))
        leg.update({"has_data": True, "score": _pace_score(gap, phase),
                    "current": f"{_fmt_pace(pace)}/km", "current_s_per_km": round(pace, 1),
                    "gap_pct": round(gap * 100, 1), "evidence": "half_prediction",
                    "half_prediction_s": round(half_prediction_s)})
        leg["sentence"] = (f"Run: Garmin predicts a {whole // 60}:{whole % 60:02d} fresh half, "
                           f"{_fmt_pace(pace)} per km. The goal is {_fmt_pace(goal)} per km "
                           "off the bike, and that needs about 5% in hand.")
        return leg
    if threshold_s_per_km and 150 <= threshold_s_per_km <= 480:
        gap = (threshold_s_per_km - goal) / goal + THRESHOLD_CUSHION
        leg.update({"has_data": True, "score": _pace_score(gap, phase),
                    "current": f"{_fmt_pace(threshold_s_per_km)}/km threshold",
                    "current_s_per_km": round(threshold_s_per_km, 1),
                    "gap_pct": round(gap * 100, 1), "evidence": "threshold"})
        leg["sentence"] = (f"Run: threshold pace is {_fmt_pace(threshold_s_per_km)} per km. "
                           f"The goal is {_fmt_pace(goal)} per km off the bike, and that "
                           "needs threshold about 8% quicker.")
        return leg
    leg["sentence"] = ("Run: not enough data. Garmin has no half prediction or "
                       "threshold pace yet.")
    return leg


def _capability(profile: Any, rows: list[dict[str, Any]], phase: str | None,
                zones: Any, half_prediction_s: Any, activities_known: bool
                ) -> dict[str, Any]:
    demands = goal_demands(profile)
    zones = zones if isinstance(zones, dict) else {}
    ftp = _number(zones.get("ftp_w"))
    lt_speed = _number(zones.get("lt_speed_mps"))
    threshold = 1000.0 / lt_speed if lt_speed else None
    legs = {
        "swim": _swim_leg(demands.get("swim"), rows if activities_known else [], phase),
        "bike": _bike_leg(demands.get("bike"), rows if activities_known else [], phase, ftp),
        "run": _run_leg(demands.get("run"), phase, _number(half_prediction_s), threshold),
    }
    scored = [leg for leg in legs.values() if leg["has_data"]]
    component: dict[str, Any] = {"legs": legs, "has_data": bool(scored), "score": None}
    if not demands:
        component["sentence"] = "No goal splits are set, so there is no pace to measure against."
        return component
    if not scored:
        component["sentence"] = "Not enough data yet to compare any leg with its goal pace."
        return component
    component["score"] = round(sum(leg["score"] for leg in scored) / len(scored))
    weakest = min(scored, key=lambda leg: leg["score"])
    component["weakest_leg"] = weakest["leg"] if weakest["score"] < 100 else None
    missing = [name for name, leg in legs.items() if not leg["has_data"]]
    component["unmeasured_legs"] = [name for name in missing if demands.get(name)]
    if weakest["score"] >= 100:
        lead = "Every leg with data is within reach of its goal pace for this point in the block."
    else:
        lead = weakest["sentence"].split(": ", 1)[-1]
        lead = f"{weakest['leg'].title()} is furthest from goal pace. {lead[0].upper()}{lead[1:]}"
    if missing:
        lead += " Not enough data for the " + " or ".join(missing) + "."
    component["sentence"] = lead
    return component


def _adherence(plan_sessions: Any, activities: Any, today: datetime.date,
               activities_known: bool, known_from: datetime.date | None = None
               ) -> dict[str, Any]:
    component: dict[str, Any] = {"has_data": False, "score": None}
    if not isinstance(plan_sessions, (list, tuple)) or not plan_sessions:
        component["sentence"] = "No stored plan to compare against."
        return component
    if not activities_known:
        component["sentence"] = "Activities could not be read, so nothing is counted as missed."
        return component
    from . import compliance
    report = compliance.build_report(list(plan_sessions),
                                     compliance.normalise_activities(activities),
                                     today=today, weeks=ADHERENCE_WEEKS, activities_ok=True,
                                     known_from=known_from)
    totals = report["totals"]
    score = totals["weighted_pct"]
    if score is None:
        component["sentence"] = "No planned session has come due in the last four weeks."
        return component
    sessions = totals["sessions"]
    # The sport named is the one whose misses cost the most: a missed swim or
    # long ride counts double and a missed lift half, as in the score itself.
    cost: dict[str, float] = {}
    for row in report["missed"]:
        weight = (compliance.KEY_WEIGHT if row["key"] else
                  compliance.LIFT_WEIGHT if row["sport"] == "lift" else
                  compliance.SESSION_WEIGHT)
        cost[row["sport"]] = cost.get(row["sport"], 0.0) + weight
    worst_sport = max(cost, key=lambda sport: cost[sport]) if cost else None
    sentence = (f"{sessions['done']} of {sessions['planned']} planned sessions done "
                "in the last four weeks.")
    if worst_sport:
        row = totals["sessions_by_sport"][worst_sport]
        name = {"swim": "swims", "bike": "rides", "run": "runs", "lift": "lifts",
                "brick": "bricks"}.get(worst_sport, f"{worst_sport} sessions")
        sentence += f" Most missed: {name}, {row['missed']} of {row['planned']}."
    component.update({
        "has_data": True, "score": min(100, int(score)), "sentence": sentence,
        "sessions_done": sessions["done"], "sessions_planned": sessions["planned"],
        "sessions_missed": sessions["missed"],
        "key_done": totals["key"]["done"], "key_due": totals["key"]["due"],
        "minutes_done": totals["done_min"], "minutes_planned": totals["planned_min"],
        "sessions_by_sport": totals["sessions_by_sport"],
        "most_missed": worst_sport,
        "window": {"start": report["start"], "end": report["end"]},
    })
    return component


def _fitness(pmc: Any, phase: str | None) -> dict[str, Any]:
    component: dict[str, Any] = {"has_data": False, "score": None}
    current = pmc.get("current") if isinstance(pmc, dict) else None
    ctl = _finite(current.get("ctl")) if isinstance(current, dict) else None
    if ctl is None:
        component["sentence"] = "No training load history yet."
        return component
    series = pmc.get("series") if isinstance(pmc.get("series"), list) else []
    values = [_finite(point.get("ctl")) for point in series if isinstance(point, dict)]
    values = [value for value in values if value is not None]
    ramp_7d = _finite(current.get("ramp_7d"))
    ramp = None
    if len(values) >= 29:
        ramp = (values[-1] - values[-29]) / 4.0       # four-week average, per week
    elif ramp_7d is not None:
        ramp = ramp_7d
    component.update({"ctl": round(ctl, 1),
                      "ramp_per_week": round(ramp, 1) if ramp is not None else None,
                      "ramp_7d": ramp_7d})
    if phase == "recovery":
        component["sentence"] = ("Recovery block. Fitness is meant to dip here, "
                                 "so it is not scored.")
        return component
    band = FITNESS_RAMP.get(phase or "")
    if ramp is None or band is None:
        component["sentence"] = "Not enough load history to read a trend."
        return component
    low, high = band
    component["target_ramp_per_week"] = [low, high]
    if ramp < low:
        score = max(0, round(100 - (low - ramp) * 20))
    elif ramp > high:
        score = max(50, round(100 - (ramp - high) * 10))
    else:
        score = 100
    moving = ("holding steady" if abs(ramp) < 0.5 else
              f"rising about {abs(ramp):.1f} a week" if ramp > 0 else
              f"falling about {abs(ramp):.1f} a week")
    if phase in ("taper", "race"):
        want = "The taper lets it drift down."
    elif phase == "peak":
        want = "Peak week wants it held."
    else:
        want = f"{(phase or 'this block').title()} wants it rising {low:g} to {high:g} a week."
    sentence = f"Fitness is {moving}. {want}"
    if ramp > high:
        sentence += " That is quicker than the plan asks."
    component.update({"has_data": True, "score": score, "sentence": sentence})
    return component


_DURABILITY_ITEMS = (
    ("swim_km", "swim", "Longest swim", "km"),
    ("ride_min", "bike", "Longest ride", "min"),
    ("run_km", "run", "Longest run", "km"),
    ("brick_run_min", "brick", "Longest run off the bike", "min"),
)


def _durability(activities: Any, today: datetime.date, phase: str | None,
                weeks_out: int | None, distances: dict[str, float],
                activities_known: bool) -> dict[str, Any]:
    component: dict[str, Any] = {"has_data": False, "score": None, "items": []}
    targets = durability_targets(phase, weeks_out, distances)
    if not targets:
        component["sentence"] = ("Recovery block. Nothing long is due yet." if phase == "recovery"
                                 else "No long-session targets for this point in the block.")
        return component
    if not activities_known:
        component["sentence"] = "Activities could not be read, so the long sessions are unknown."
        return component
    best = longest_efforts(activities, today)

    def show(value: float, unit: str) -> str:
        return _fmt_minutes(value) if unit == "min" else f"{value:g} km"

    items = []
    for key, sport, label, unit in _DURABILITY_ITEMS:
        if key not in targets:
            continue
        target = float(targets[key])
        actual = float(best.get(key) or 0.0)
        ratio = min(1.0, actual / target) if target > 0 else 1.0
        items.append({"key": key, "sport": sport, "label": label, "unit": unit,
                      "actual": round(actual, 1), "target": round(target, 1),
                      "pct": round(ratio * 100),
                      "actual_text": show(round(actual, 1), unit) if actual else "none",
                      "target_text": show(round(target, 1), unit)})
    score = round(sum(item["pct"] for item in items) / len(items))
    shortest = min(items, key=lambda item: item["pct"])
    if shortest["pct"] >= 100:
        sentence = "The longest swim, ride and run of the last six weeks all meet this point in the block."
    elif shortest["actual"]:
        sentence = (f"{shortest['label']} in six weeks is {shortest['actual_text']}. "
                    f"This point in {phase or 'the block'} asks for about {shortest['target_text']}.")
    else:
        what = {"swim": "swim", "bike": "ride", "run": "run",
                "brick": "run off the bike"}[shortest["sport"]]
        sentence = (f"No {what} recorded in six weeks. This point in {phase or 'the block'} "
                    f"asks for about {shortest['target_text']}.")
    component.update({"has_data": True, "score": score, "items": items, "sentence": sentence,
                      "shortest": shortest["key"] if shortest["pct"] < 100 else None})
    return component


def readiness_v2(*, profile: Any, days_left: Any = None, today: Any = None,
                 activities: Any = None, activities_ok: bool | None = None,
                 activities_known_from: Any = None,
                 plan_sessions: Any = None, pmc: Any = None, zones: Any = None,
                 half_prediction_s: Any = None) -> dict[str, Any]:
    """Phase-relative 70.3 readiness from four parts. Pure, and never raises.

    ``activities`` is the raw ``garmin_source.get_recent_load(42)['activities']``
    list; ``plan_sessions`` is ``compliance.normalise_plan(...)`` output;
    ``pmc`` is ``fitness_trend.get_pmc()``; ``zones`` is ``zones.get()``;
    ``half_prediction_s`` is Garmin's half-marathon prediction in seconds.
    Any of them may be missing: that part then reports ``has_data: False`` and
    its weight is shared among the parts that do have data.
    """
    day = _as_date(today) or _local_today()
    distances = race_distances(profile)
    position = block_position(profile, day)
    phase, weeks_out = position["phase"], position["weeks_out"]
    has_list = isinstance(activities, (list, tuple))
    # Calling a session missed needs a list that is known to be complete.
    activities_known = has_list and activities_ok is not False
    # A long ride or a swim pace only needs the recording itself, so an older
    # list Garmin could not refresh still counts as evidence. An untrusted
    # list with nothing measured in it is no evidence at all.
    evidence_known = activities_known or (has_list and any(
        isinstance(row, dict) and not row.get("manual") for row in activities))
    rows = _recent(activities, day, DURABILITY_WINDOW_DAYS)

    builders = {
        "adherence": lambda: _adherence(plan_sessions, activities, day, activities_known,
                                        _as_date(activities_known_from)),
        "capability": lambda: _capability(profile, rows, phase, zones, half_prediction_s,
                                          evidence_known),
        "fitness": lambda: _fitness(pmc, phase),
        "durability": lambda: _durability(activities, day, phase, weeks_out, distances,
                                          evidence_known),
    }
    components: dict[str, Any] = {}
    for name, build in builders.items():
        try:
            component = build()
        except Exception:  # noqa: BLE001 - one bad input must not blank the ring
            component = {"has_data": False, "score": None,
                         "sentence": "This part could not be worked out."}
        component["label"] = V2_LABELS[name]
        component["weight"] = V2_WEIGHTS[name]
        components[name] = component

    live_weight = sum(V2_WEIGHTS[name] for name, c in components.items() if c["has_data"])
    for name, component in components.items():
        component["effective_weight"] = (round(V2_WEIGHTS[name] / live_weight, 3)
                                         if component["has_data"] and live_weight else 0.0)
    score = None
    capped_by = None
    if live_weight:
        score = round(sum(V2_WEIGHTS[name] * c["score"]
                          for name, c in components.items() if c["has_data"]) / live_weight)
        score = max(0, min(100, score))
        # Absent evidence is not evidence of readiness. When the parts that
        # could be scored carry less than half the weight, the number is held
        # down, exactly as an unknown long run holds a marathon.
        if live_weight < MIN_COVERAGE - 1e-9 and score > UNVERIFIED_CEILING:
            score = UNVERIFIED_CEILING
            capped_by = "missing_data"
        unmeasured = (components["capability"].get("unmeasured_legs") or []
                      if components["capability"]["has_data"] else [])
        if unmeasured and capped_by is None and score > UNMEASURED_LEG_CEILING:
            score = UNMEASURED_LEG_CEILING
            capped_by = "unmeasured_leg"

    limiter = None
    scored = [name for name in V2_ORDER if components[name]["has_data"]]
    if scored:
        lowest = min(scored, key=lambda name: components[name]["score"])
        if components[lowest]["score"] < 85:
            limiter = lowest
    missing = [name for name in V2_ORDER if not components[name]["has_data"]]
    if score is None:
        label = "Not enough data"
        note = "Not enough data yet to score this."
    else:
        label = ("Race ready" if score >= 85 and phase in ("peak", "taper", "race") else
                 "On track" if score >= 85 else "Close" if score >= 70 else
                 "Behind" if score >= 50 else "Well behind")
        if capped_by == "missing_data":
            seen = " and ".join(V2_LABELS[name].lower() for name in scored)
            note = (f"Held to {UNVERIFIED_CEILING}: only {seen} could be scored. "
                    "The rest has no data yet.")
        elif capped_by == "unmeasured_leg":
            legs = components["capability"]["legs"]
            names = components["capability"]["unmeasured_legs"]
            note = (f"Held to {UNMEASURED_LEG_CEILING}: the "
                    + " and ".join(names)
                    + (" has" if len(names) == 1 else " have")
                    + " no recent evidence against goal pace. "
                    + legs[names[0]]["sentence"])
        elif limiter:
            note = f"{V2_LABELS[limiter]} is the limiter. {components[limiter]['sentence']}"
        else:
            note = "Nothing is holding this back right now."

    return {
        "available": True,
        "version": 2,
        "score": score,
        "label": label,
        "capped_by": capped_by,
        "coverage": round(live_weight, 2),
        "limiter": limiter,
        "limiter_note": note,
        "event_label": event_label(profile),
        "days_left": days_left if isinstance(days_left, int) and not isinstance(days_left, bool) else None,
        "phase": phase,
        "weeks_out": weeks_out,
        "components": components,
        "component_order": list(V2_ORDER),
        "missing": missing,
        "goal": goal_demands(profile),
        # Kept for older readers; the volume buckets no longer drive a 70.3.
        "lowest_volume_bucket": None,
        "basis": ("Scored against where this block should be today, not against race day. "
                  "Freshness is not part of it."),
    }


# =========================================================================
# Live read
# =========================================================================

_SLOW_TTL_S = 600
_slow_lock = threading.Lock()
_slow_cache: dict[str, Any] = {"key": None, "ts": 0.0, "value": None}


def clear_cache() -> None:
    with _slow_lock:
        _slow_cache.update({"key": None, "ts": 0.0, "value": None})


def _try(fn: Any) -> Any:
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return None


def _half_prediction_seconds() -> float | None:
    from . import garmin_source
    raw = garmin_source.get_client().get_race_predictions()
    item = raw[-1] if isinstance(raw, list) and raw else raw
    value = item.get("timeHalfMarathon") if isinstance(item, dict) else None
    return _number(value)


def _slow_inputs(key: str) -> dict[str, Any]:
    """The inputs that move at most once a day: fitness chart, zones and the
    race prediction. Cached briefly so one page load does not fetch them for
    the ring, the sheet and the coach separately."""
    now = time.time()
    with _slow_lock:
        if _slow_cache["key"] == key and now - _slow_cache["ts"] < _SLOW_TTL_S:
            return dict(_slow_cache["value"])
    from . import fitness_trend, zones as zones_module
    value = {
        "pmc": _try(lambda: fitness_trend.get_pmc(60)),
        "zones": _try(zones_module.get),
        "half_prediction_s": _try(_half_prediction_seconds),
    }
    with _slow_lock:
        _slow_cache.update({"key": key, "ts": time.time(), "value": dict(value)})
    return value


def window_load(activities: Any, today: datetime.date, days: int = 14) -> dict[str, Any]:
    """``by_sport`` totals for the last ``days``, from a longer activity list."""
    by_sport: dict[str, dict[str, float]] = {}
    for row in _recent(activities, today, days):
        bucket = by_sport.setdefault(_sport(row), {"sessions": 0, "km": 0.0, "hours": 0.0})
        bucket["sessions"] += 1
        bucket["km"] += _number(row.get("km")) or 0.0
        bucket["hours"] += (_number(row.get("minutes")) or 0.0) / 60
    for bucket in by_sport.values():
        bucket["km"] = round(bucket["km"], 1)
        bucket["hours"] = round(bucket["hours"], 1)
    return {"period_days": days, "by_sport": by_sport}


_UNSET: Any = object()


def slow_inputs(today: Any = None) -> dict[str, Any]:
    """Fitness chart, zones and half prediction for the active event. Never raises."""
    try:
        from . import config
        day = _as_date(today) or config.local_today()
        profile = config.active_event_profile()
        return _slow_inputs(f"{profile.get('id')}:{day.isoformat()}")
    except Exception:  # noqa: BLE001
        return {"pmc": None, "zones": None, "half_prediction_s": None}


def live(*, load42: Any = None, training_load: Any = _UNSET, readiness_score: Any = _UNSET,
         today: Any = None) -> dict[str, Any]:
    """Readiness for the active event from live data. Never raises.

    ``load42`` is a ``garmin_source.get_recent_load(42)`` result when the
    caller already has one. ``training_load`` and ``readiness_score`` matter
    only to the volume model; a caller that has them (verified current) passes
    them, otherwise they are read here.
    """
    try:
        from . import config, garmin_source
        profile = config.active_event_profile()
        day = _as_date(today) or config.local_today()
        days_left = (_try(config.race_phase) or {}).get("days_remaining")
        if not isinstance(load42, dict):
            load42 = _try(lambda: garmin_source.get_recent_load(LONG_RUN_WINDOW_DAYS)) or {}
        activities = load42.get("activities")

        if not is_half_iron(profile):
            if training_load is _UNSET:
                raw = _try(garmin_source.get_training_load) or {}
                _, checked = garmin_source.reconcile_freshness({}, raw, load42)
                training_load = garmin_source.current_training_load(checked)
            if readiness_score is _UNSET:
                readiness_score = None
                morning = ((_try(garmin_source.get_readiness) or {})
                           .get("training_readiness") or {})
                if (morning.get("freshness") or {}).get("is_current") is True:
                    readiness_score = morning.get("score")
            return readiness(load14=window_load(activities, day, 14),
                             training_load=training_load, readiness_score=readiness_score,
                             days_left=days_left, profile=profile, activities=activities)

        from . import compliance
        start = day - datetime.timedelta(days=LONG_RUN_WINDOW_DAYS)
        # Adherence looks back four full weeks plus this one: 35 days at most.
        _, ok, known_from = compliance.activities_from_load(
            load42, start=day - datetime.timedelta(days=35), today=day)
        plan = _try(lambda: compliance.planned_sessions(
            start, day + datetime.timedelta(days=7)))
        slow = slow_inputs(day)
        return readiness_v2(profile=profile, days_left=days_left, today=day,
                            activities=activities, activities_ok=ok,
                            activities_known_from=known_from, plan_sessions=plan,
                            pmc=slow.get("pmc"), zones=slow.get("zones"),
                            half_prediction_s=slow.get("half_prediction_s"))
    except Exception as error:  # noqa: BLE001
        return {"available": False, "components": {},
                "reason": f"race readiness could not be worked out ({type(error).__name__})"}
