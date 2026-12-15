"""Today's lift, with the weight to put on the bar for each exercise.

The Lifting tab answers one question: what am I lifting today, and at what
weight. This module answers it from two real sources and nothing else:

* the planned lift, from ``plan_strength`` (and the split it was seeded from);
* the sets the athlete actually logged, from Hevy.

**A weight is never invented.** Every number returned here is either a load the
athlete has lifted, or that load plus one step of the increment his own history
shows the equipment makes. An exercise with no logged weight gets no number.

The rule is double progression, stated once:

    If every working set last time reached the top of today's rep range, add
    one increment. Otherwise hold the same weight.

Four things can turn a "progress" into a "hold", and each is reported with a
reason rather than applied silently:

* the plan says today is not a heavy day (its own cue says "same loads");
* the last session is too old to progress from;
* fewer working sets were done last time than are planned today;
* the next step up is a big jump for that weight.

Everything here is a pure function of its arguments. The route module does the
reading; tests need no network.
"""
from __future__ import annotations

import datetime
import re
from typing import Any

from . import hevy_exercises, strength_context
from . import strength_weights as sw

# Weight evidence older than this is held, never progressed. Shared with the
# coach's strength context so both surfaces agree on what "stale" means.
STALE_DAYS = strength_context.STALE_ANCHOR_DAYS

# A step is taken only when it is small in absolute terms or small relative to
# the load. Inferring an increment from a short history can overshoot (a single
# logged 50 lb set is "explained" by a 10 lb step), and a 20% jump is not a
# progression. Small plates stay allowed: 20 to 22.5 lb is a real next dumbbell.
MAX_STEP_LB = 5.0
MAX_STEP_PCT = 0.10

# How far ahead to look for the next planned lift when today has none.
LOOKAHEAD_DAYS = 60

# Only a heavy day moves the weight up. The seeded plan's moderate and light
# cues say "same loads", and the target must not contradict the plan.
_PROGRESS_LEVELS = {"", "heavy"}

_TIMED_RE = re.compile(r"\d\s*(?:s|sec|secs|seconds|min|mins|minutes)\b", re.I)
_RANGE_RE = re.compile(r"(\d+)\s*(?:-|–|to)\s*(\d+)")
_SINGLE_RE = re.compile(r"(\d+)")
_LINE_RE = re.compile(r"^(?P<title>.+?)\s+[—–-]\s+(?P<sets>\d+)\s*[×xX]\s*(?P<reps>.*)$")
_QUALIFIER_RE = re.compile(r"\(([^)]*)\)")


# ------------------------------------------------------------------ small helpers

def _as_date(value: Any, tz: Any = None) -> datetime.date | None:
    """Calendar date of a Hevy timestamp, in the athlete's zone when given.

    Hevy stores UTC. An evening lift on the west coast is already "tomorrow"
    in UTC, so reading the first ten characters files it on the wrong day.
    """
    if isinstance(value, datetime.datetime):
        moment = value
    elif isinstance(value, datetime.date):
        return value
    else:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            moment = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                return datetime.date.fromisoformat(text[:10])
            except ValueError:
                return None
    if tz is not None and moment.tzinfo is not None:
        try:
            moment = moment.astimezone(tz)
        except Exception:  # noqa: BLE001 - a bad zone must not lose the date
            pass
    return moment.date()


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = int(value)
    return number if number >= 1 and number == value else None


def _plain(text: Any) -> str | None:
    """A stored cue, safe to show on the Lifting tab, or None.

    The tab carries no injury wording. A cue that mentions one is dropped
    rather than edited: a half-sentence reads worse than no sentence.
    """
    value = str(text or "").strip()
    if not value or "shoulder" in value.casefold():
        return None
    return value.replace(" — ", ", ").replace("—", "-")


def fmt_lb(value: Any) -> str | None:
    """'140 lb' or '22.5 lb'. None when there is no number to show."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return f"{float(value):g} lb"


def parse_reps(label: Any) -> dict[str, Any]:
    """Read a reps label such as '8-10 each leg' or '30-40 s each side'.

    Returns the low and high end of the range, or ``timed`` for holds. A timed
    exercise has no rep target, so it can never be progressed by this rule.
    """
    text = str(label or "").strip()
    if not text:
        return {"low": None, "high": None, "timed": False}
    if _TIMED_RE.search(text):
        return {"low": None, "high": None, "timed": True}
    match = _RANGE_RE.search(text)
    if match:
        low, high = int(match.group(1)), int(match.group(2))
        if 1 <= low <= high:
            return {"low": low, "high": high, "timed": False}
    single = _SINGLE_RE.search(text)
    if single and int(single.group(1)) >= 1:
        value = int(single.group(1))
        return {"low": value, "high": value, "timed": False}
    return {"low": None, "high": None, "timed": False}


# ------------------------------------------------------------- planned exercises

def _planned(title: Any, sets: Any, reps: Any, *, template_id: Any = None,
             rest_seconds: Any = None, routine_weight_kg: Any = None,
             routine_provenance: Any = None,
             routine_derivation: Any = None) -> dict[str, Any]:
    parsed = parse_reps(reps)
    return {
        "title": str(title or "").strip() or "Exercise",
        "sets": _positive_int(sets),
        "reps": str(reps or "").strip(),
        "rep_low": parsed["low"],
        "rep_high": parsed["high"],
        "timed": parsed["timed"],
        "exercise_template_id": str(template_id).strip() if template_id else None,
        "rest_seconds": _positive_int(rest_seconds),
        "routine_weight_kg": routine_weight_kg,
        "routine_provenance": routine_provenance,
        "routine_derivation": routine_derivation,
    }


def _reps_label(sets: list[dict[str, Any]]) -> str:
    """One label across the working sets: '5-6', '8', or '40 s'."""
    reps: list[int] = []
    seconds: list[int] = []
    for item in sets:
        rep_range = item.get("rep_range")
        if isinstance(rep_range, dict):
            reps += [int(v) for v in (rep_range.get("start"), rep_range.get("end"))
                     if _positive_int(v)]
        elif _positive_int(item.get("reps")):
            reps.append(int(item["reps"]))
        elif _positive_int(item.get("duration_seconds")):
            seconds.append(int(item["duration_seconds"]))
    if reps:
        return f"{min(reps)}-{max(reps)}" if max(reps) != min(reps) else str(min(reps))
    if seconds:
        return (f"{min(seconds)} s" if min(seconds) == max(seconds)
                else f"{min(seconds)}-{max(seconds)} s")
    return ""


def _from_routine(routine: Any, template_titles: dict[str, str]) -> list[dict[str, Any]]:
    """Exercises of a stored Hevy routine, the shape ``validate_routine`` keeps."""
    if not isinstance(routine, dict):
        return []
    out: list[dict[str, Any]] = []
    for exercise in routine.get("exercises") or []:
        if not isinstance(exercise, dict):
            continue
        working = [item for item in exercise.get("sets") or []
                   if isinstance(item, dict) and item.get("type") != "warmup"]
        if not working:
            continue
        template_id = str(exercise.get("exercise_template_id") or "").strip()
        title = (template_titles.get(template_id) or exercise.get("title")
                 or exercise.get("exercise_name") or "")
        # A routine weight was already tied to verified history when the routine
        # was agreed. Keep the heaviest working one so the tab shows the same
        # number Hevy holds.
        carried = [item for item in working
                   if sw._is_finite_number(item.get("weight_kg")) and item["weight_kg"] > 0
                   and item.get("weight_provenance") in ("hevy_history", "hevy_derived")]
        top = max(carried, key=lambda item: float(item["weight_kg"])) if carried else None
        out.append(_planned(
            title, len(working), _reps_label(working), template_id=template_id or None,
            rest_seconds=exercise.get("rest_seconds"),
            routine_weight_kg=float(top["weight_kg"]) if top else None,
            routine_provenance=top.get("weight_provenance") if top else None,
            routine_derivation=top.get("derivation") if top else None,
        ))
    return out


def _from_structure(main: Any) -> list[dict[str, Any]]:
    """Exercises parsed from a seeded lift's ``structure.main`` line.

    The seed writes 'Front Squat — 3×5-6; Lat Pulldown — 3×8-10; ...'. That
    line is what the calendar shows for the date, with the phase's set dose
    already applied, so it is read in preference to the split template.
    Returns an empty list when any part does not parse, so the caller falls
    back to the split rather than showing half a session.
    """
    text = str(main or "").strip()
    if not text:
        return []
    out: list[dict[str, Any]] = []
    for part in text.split(";"):
        part = part.strip()
        if not part:
            continue
        match = _LINE_RE.match(part)
        if not match:
            return []
        out.append(_planned(match.group("title"), int(match.group("sets")),
                            match.group("reps")))
    return out


def split_day_for(lift: Any, split_days: Any) -> dict[str, Any] | None:
    """The split day a planned lift is named after, or None."""
    if not isinstance(lift, dict) or not isinstance(split_days, (list, tuple)):
        return None
    title = str(lift.get("title") or "").strip().casefold()
    if not title:
        return None
    days = [d for d in split_days if isinstance(d, dict)]
    for day in days:
        if str(day.get("name") or "").strip().casefold() == title:
            return day
    for day in days:
        name = str(day.get("name") or "").strip()
        if name and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", title, re.IGNORECASE):
            return day
    return None


def planned_exercises(lift: Any, split_days: Any = None,
                      template_titles: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """What the planned lift asks for, exercise by exercise.

    Read in order of authority: a stored Hevy routine, then the seeded
    session line, then the split day the lift is named after.
    """
    if not isinstance(lift, dict):
        return []
    titles = template_titles if isinstance(template_titles, dict) else {}
    day = split_day_for(lift, split_days)
    by_title = {}
    for exercise in (day or {}).get("exercises") or []:
        if isinstance(exercise, dict) and exercise.get("title"):
            by_title[hevy_exercises.normalize(exercise["title"])] = exercise

    planned = _from_routine(lift.get("routine"), titles)
    if not planned:
        structure = lift.get("structure")
        planned = _from_structure(structure.get("main") if isinstance(structure, dict) else None)
    if not planned and day:
        planned = [_planned(e.get("title"), e.get("sets"), e.get("reps"),
                            rest_seconds=e.get("rest_seconds"))
                   for e in day.get("exercises") or [] if isinstance(e, dict)]
    for item in planned:
        template = by_title.get(hevy_exercises.normalize(item["title"]))
        if template and item["rest_seconds"] is None:
            item["rest_seconds"] = _positive_int(template.get("rest_seconds"))
    return planned


# ------------------------------------------------------------------ Hevy history

def index_history(workouts: Any, *, tz: Any = None) -> dict[str, dict[str, Any]]:
    """Logged sets grouped by exercise, newest session first.

    Keyed by Hevy template id (or the title when a row has none). Each entry
    keeps every weight ever logged for the exercise, warm-ups included, because
    a warm-up is still evidence of what the equipment can be loaded to.
    """
    index: dict[str, dict[str, Any]] = {}
    if not isinstance(workouts, (list, tuple)):
        return index
    for workout in workouts:
        if not isinstance(workout, dict):
            continue
        date = _as_date(workout.get("start_time"), tz)
        if date is None:
            continue
        for exercise in workout.get("exercises") or []:
            if not isinstance(exercise, dict):
                continue
            title = str(exercise.get("title") or "").strip()
            template_id = str(exercise.get("exercise_template_id") or "").strip()
            key = template_id or ("title:" + hevy_exercises.normalize(title))
            if key == "title:":
                continue
            entry = index.setdefault(key, {
                "key": key, "exercise_template_id": template_id or None,
                "title": title, "sessions": [], "observed_lb": [], "times_logged": 0,
            })
            if title and not entry["title"]:
                entry["title"] = title
            sets: list[dict[str, Any]] = []
            for item in exercise.get("sets") or []:
                if not isinstance(item, dict):
                    continue
                weight_kg = item.get("weight_kg")
                weighted = sw._is_finite_number(weight_kg) and float(weight_kg) > 0
                weight_lb = sw.history_weight_lb(float(weight_kg)) if weighted else None
                if weight_lb is not None:
                    entry["observed_lb"].append(weight_lb)
                if item.get("type") == "warmup":
                    continue
                reps = _positive_int(item.get("reps"))
                seconds = _positive_int(item.get("duration_seconds"))
                if weight_lb is None and reps is None and seconds is None:
                    continue
                sets.append({
                    "weight_lb": weight_lb,
                    "weight_kg": float(weight_kg) if weighted else None,
                    "reps": reps,
                    "duration_seconds": seconds,
                })
            if sets:
                entry["times_logged"] += 1
                entry["sessions"].append({
                    "date": date.isoformat(),
                    "workout_id": workout.get("id"),
                    "sets": sets,
                })
    for entry in index.values():
        entry["sessions"].sort(key=lambda s: s["date"], reverse=True)
    return index


def _qualifier(title: Any) -> str:
    """The equipment a title names in brackets: 'dumbbell', or '' for none."""
    parts = [part.strip().casefold() for part in _QUALIFIER_RE.findall(str(title or ""))]
    return " ".join(part for part in parts if part)


def match_history(planned: dict[str, Any],
                  history: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """The athlete's own log for a planned exercise, or None.

    An exact template id wins. Otherwise the title must be the same movement:
    identical, or identical once the equipment qualifier is ignored ("Incline
    Bench Press" is "Incline Bench Press (Dumbbell)"). When several equipment
    variants qualify, the one logged most often wins. A plan that names its
    equipment is never answered from a different one: 135 lb on a barbell says
    nothing about the dumbbells. A looser word match is deliberately not
    accepted either: a number from the wrong exercise is worse than no number.
    """
    if not isinstance(planned, dict) or not isinstance(history, dict):
        return None
    template_id = planned.get("exercise_template_id")
    if template_id and template_id in history and history[template_id]["sessions"]:
        return history[template_id]
    title = planned.get("title") or ""
    wanted = hevy_exercises.normalize(title)
    if not wanted:
        return None
    equipment = _qualifier(title)
    pool = [{"id": key, "title": entry["title"]} for key, entry in history.items()
            if entry["sessions"] and entry["title"]
            and (not equipment or _qualifier(entry["title"]) in ("", equipment))]
    counts = {key: entry["times_logged"] for key, entry in history.items()}
    found = hevy_exercises.find_existing(pool, title, history_ids=counts)
    if not found or hevy_exercises.normalize(found.get("title")) != wanted:
        return None
    return history.get(str(found["id"]))


def _session_label(sets: list[dict[str, Any]]) -> str:
    parts = []
    for item in sets:
        if item.get("weight_lb") is not None and item.get("reps"):
            parts.append(f"{item['weight_lb']:g} x {item['reps']}")
        elif item.get("reps"):
            parts.append(f"{item['reps']} reps")
        elif item.get("duration_seconds"):
            parts.append(f"{item['duration_seconds']} s")
    return ", ".join(parts)


def _last_session(session: dict[str, Any], today: datetime.date) -> dict[str, Any]:
    date = _as_date(session.get("date"))
    return {
        "date": session.get("date"),
        "days_ago": (today - date).days if date else None,
        "sets": [{"weight_lb": s.get("weight_lb"), "reps": s.get("reps"),
                  "duration_seconds": s.get("duration_seconds")} for s in session["sets"]],
        "label": _session_label(session["sets"]),
    }


# ------------------------------------------------------------------ the rule

def next_step(anchor_lb: float, observed_lb: list[float]) -> dict[str, Any]:
    """The next loadable weight above ``anchor_lb``, and how it was found.

    When a standard increment explains the exercise's history the step is that
    increment. When none does (a selector stack that produced 192, 332 and
    392 lb), the only weights known to exist are the ones already used, so the
    step is the next heavier one of those.
    """
    increment = sw.infer_increment_lb(observed_lb)
    if sw.increment_explains(observed_lb, increment):
        return {"increment_lb": increment, "candidate_lb": anchor_lb + increment,
                "rounding": "increment"}
    heavier = sorted({float(v) for v in observed_lb
                      if sw._is_finite_number(v) and float(v) > anchor_lb + 0.01})
    return {"increment_lb": None, "candidate_lb": heavier[0] if heavier else None,
            "rounding": "nearest_observed"}


def step_is_small(anchor_lb: float, candidate_lb: float) -> bool:
    step = candidate_lb - anchor_lb
    return 0 < step <= max(MAX_STEP_LB, anchor_lb * MAX_STEP_PCT) + 1e-9


def _none_provenance(reason: str) -> dict[str, Any]:
    return {"source": "none", "weight_provenance": None, "weight_kg": None,
            "exercise_template_id": None, "matched_title": None, "anchor": None,
            "derivation": None, "hevy_writable": False, "rule": reason,
            "explanation": "No weight has been logged for this exercise in Hevy."}


def target_for(planned: dict[str, Any], entry: dict[str, Any] | None, *,
               today: datetime.date, allow_progress: bool = True,
               history_available: bool = True) -> dict[str, Any]:
    """Today's target for one planned exercise, with the evidence it rests on.

    ``history_available=False`` means Hevy could not be read at all. The answer
    is still "no number", but it says so instead of claiming nothing was logged.
    """
    out: dict[str, Any] = {
        "target_weight_lb": None, "target_basis": "no_history",
        "target_reason": "no_history", "target_label": "Set in Hevy",
        "note": "No weight logged yet. Set it in Hevy.",
        "increment_lb": None, "last_session": None, "load": "unknown",
        "stale": False, "matched_title": None,
        "provenance": _none_provenance("no_history"),
    }
    if not history_available:
        out.update({
            "target_reason": "hevy_unavailable",
            "note": "Hevy could not be read. Set the weight in Hevy.",
            "provenance": {**_none_provenance("hevy_unavailable"),
                           "explanation": "Hevy could not be read, so there is no "
                                          "logged weight to work from."},
        })
    session = None
    if isinstance(entry, dict):
        session = next((s for s in entry.get("sessions") or [] if s.get("sets")), None)

    # A weight written into the planned routine was verified when the routine
    # was agreed. It is the number Hevy already holds for today, so it stands.
    routine_kg = planned.get("routine_weight_kg")
    if sw._is_finite_number(routine_kg) and float(routine_kg) > 0:
        weight_lb = sw.history_weight_lb(float(routine_kg))
        out.update({
            "target_weight_lb": weight_lb, "target_basis": "hold",
            "target_reason": "routine_weight", "target_label": fmt_lb(weight_lb),
            "note": "Weight from the planned routine.", "load": "weighted",
            "matched_title": (entry or {}).get("title"),
            "last_session": _last_session(session, today) if session else None,
            "provenance": {
                "source": "routine", "weight_provenance": planned.get("routine_provenance"),
                "weight_kg": float(routine_kg),
                "exercise_template_id": planned.get("exercise_template_id"),
                "matched_title": (entry or {}).get("title"), "anchor": None,
                "derivation": planned.get("routine_derivation"), "hevy_writable": True,
                "rule": "routine_weight",
                "explanation": f"{weight_lb:g} lb is the weight already set in the planned routine.",
            },
        })
        if isinstance(entry, dict) and entry.get("observed_lb"):
            out["increment_lb"] = sw.infer_increment_lb(entry["observed_lb"])
        return out

    if session is None:
        return out

    out["matched_title"] = entry.get("title")
    out["last_session"] = _last_session(session, today)
    weighted = [s for s in session["sets"] if s.get("weight_lb") and s.get("reps")]
    if not weighted:
        timed = all(s.get("duration_seconds") and not s.get("reps") for s in session["sets"])
        out.update({
            "target_basis": "hold", "target_reason": "timed" if timed else "bodyweight",
            "target_label": "Timed" if timed else "Bodyweight",
            "note": "No added weight last time.", "load": "bodyweight",
            "provenance": {**_none_provenance("bodyweight"),
                           "exercise_template_id": entry.get("exercise_template_id"),
                           "matched_title": entry.get("title"),
                           "explanation": "Logged without added weight."},
        })
        return out

    anchor = max(weighted, key=lambda s: (s["weight_lb"], s["reps"]))
    anchor_lb = float(anchor["weight_lb"])
    observed = list(entry.get("observed_lb") or [anchor_lb])
    step = next_step(anchor_lb, observed)
    last_date = _as_date(session.get("date"))
    days_ago = (today - last_date).days if last_date else None
    stale = days_ago is not None and days_ago > STALE_DAYS
    rep_high = planned.get("rep_high")
    planned_sets = planned.get("sets") or 1
    hit_top = bool(rep_high) and all(s["reps"] >= rep_high for s in weighted)
    anchor_record = {"weight_lb": anchor_lb, "weight_kg": anchor["weight_kg"],
                     "reps": anchor["reps"], "date": session.get("date")}
    template_id = entry.get("exercise_template_id")

    def hold(reason: str, note: str) -> dict[str, Any]:
        out.update({
            "target_weight_lb": anchor_lb, "target_basis": "hold",
            "target_reason": reason, "target_label": fmt_lb(anchor_lb), "note": note,
            "increment_lb": step["increment_lb"], "load": "weighted", "stale": stale,
            "provenance": {
                "source": "hevy_history", "weight_provenance": "hevy_history",
                "weight_kg": anchor["weight_kg"], "exercise_template_id": template_id,
                "matched_title": entry.get("title"), "anchor": anchor_record,
                "derivation": None, "hevy_writable": bool(template_id), "rule": reason,
                "explanation": (f"{anchor_lb:g} lb x {anchor['reps']} on "
                                f"{session.get('date')}, held."),
            },
        })
        return out

    if stale:
        return hold("stale_history", f"Last done {days_ago} days ago. Start here and adjust.")
    if not rep_high:
        return hold("no_rep_target", "Same weight as last time.")
    if not hit_top:
        return hold("not_top_of_range",
                    f"Same weight. Hit {rep_high} on every set to move up.")
    if not allow_progress:
        return hold("plan_holds_load", "Same weight today.")
    if len(weighted) < planned_sets:
        return hold("fewer_sets",
                    f"Same weight. Do all {planned_sets} sets of {rep_high} to move up.")
    candidate = step["candidate_lb"]
    if candidate is None:
        return hold("no_next_weight", "Top of the range last time. Go up in Hevy when ready.")
    if not step_is_small(anchor_lb, candidate):
        return hold("step_too_large",
                    "Top of the range last time. The next jump is big. Go up in Hevy when ready.")

    target_lb = sw.snap_lb(candidate)
    added = target_lb - anchor_lb
    provenance: dict[str, Any] = {
        "source": "hevy_derived", "weight_provenance": None,
        "weight_kg": sw.lb_to_kg(target_lb), "exercise_template_id": template_id,
        "matched_title": entry.get("title"), "anchor": anchor_record,
        "derivation": None, "hevy_writable": False, "rule": "progress",
        "explanation": (f"{target_lb:g} lb = {anchor_lb:g} lb x {anchor['reps']} on "
                        f"{session.get('date')}, plus {added:g} lb."),
    }
    if step["rounding"] == "nearest_observed":
        # The heavier weight is itself a load he has lifted on this machine.
        exact = next((s for sess in entry["sessions"] for s in sess["sets"]
                      if s.get("weight_lb") is not None
                      and abs(s["weight_lb"] - target_lb) <= 0.01), None)
        if exact and template_id:
            provenance.update({"weight_provenance": "hevy_history",
                               "weight_kg": exact["weight_kg"], "hevy_writable": True})
    elif template_id:
        # Inside the write boundary's band the step is a verifiable derivation,
        # so a routine carrying it would pass ``hevy_actions.validate_routine``.
        pct = target_lb / anchor_lb
        if sw.MIN_DERIVATION_PCT <= pct <= sw.MAX_DERIVATION_PCT:
            try:
                derived = sw.derive_working_weight(
                    anchor_weight_kg=anchor["weight_kg"], anchor_reps=anchor["reps"],
                    anchor_date=str(session.get("date")), exercise_template_id=template_id,
                    pct=pct, increment_lb=step["increment_lb"], observed_lb=observed)
            except sw.WeightDerivationError:
                derived = None
            if derived and abs(derived["weight_lb"] - target_lb) <= 0.01:
                provenance.update({"weight_provenance": "hevy_derived",
                                   "weight_kg": derived["weight_kg"],
                                   "derivation": derived["derivation"],
                                   "hevy_writable": True})
    out.update({
        "target_weight_lb": target_lb, "target_basis": "progress",
        "target_reason": "top_of_range", "target_label": fmt_lb(target_lb),
        "note": f"Every set hit {rep_high} last time. Up {added:g} lb.",
        "increment_lb": step["increment_lb"] if step["increment_lb"] else added,
        "load": "weighted", "stale": False, "provenance": provenance,
    })
    return out


# ------------------------------------------------------------------ the payload

def pick_lift(lifts: Any, today: datetime.date) -> dict[str, Any] | None:
    """Today's planned lift, else the next one on the calendar."""
    upcoming = []
    for lift in lifts if isinstance(lifts, (list, tuple)) else []:
        if not isinstance(lift, dict):
            continue
        date = _as_date(lift.get("date"))
        if date is not None and date >= today:
            upcoming.append((date, lift))
    if not upcoming:
        return None
    upcoming.sort(key=lambda pair: pair[0])
    return upcoming[0][1]


def _hevy_block(workouts: Any, connected: bool, reason: Any, today: datetime.date,
                tz: Any) -> dict[str, Any]:
    dates = []
    logged_today = None
    for workout in workouts if isinstance(workouts, (list, tuple)) else []:
        if not isinstance(workout, dict):
            continue
        date = _as_date(workout.get("start_time"), tz)
        if date is None:
            continue
        dates.append(date)
        if date == today and logged_today is None:
            logged_today = {"workout_id": workout.get("id"),
                            "title": str(workout.get("title") or "Workout"),
                            "date": date.isoformat()}
    return {
        "connected": bool(connected),
        "reason": None if connected else (str(reason) if reason else "Hevy is not connected"),
        "workouts_read": len(dates),
        "last_logged": max(dates).isoformat() if dates else None,
        "logged_today": logged_today,
    }


def build_today(*, today: datetime.date, lifts: Any, split_days: Any = None,
                workouts: Any = None, template_titles: dict[str, str] | None = None,
                hevy_connected: bool = True, hevy_reason: Any = None,
                tz: Any = None) -> dict[str, Any]:
    """Everything ``GET /api/lifting/today`` returns.

    ``lifts`` are ``plan_strength`` rows from today onward, ``split_days`` the
    stored or default split, ``workouts`` the logged Hevy history. All three
    are passed in, so this function reads nothing.
    """
    hevy = _hevy_block(workouts, hevy_connected, hevy_reason, today, tz)
    payload: dict[str, Any] = {
        "date": today.isoformat(), "unit": "lb", "has_lift": False, "is_today": False,
        "lift": None, "hevy": hevy,
    }
    lift = pick_lift(lifts, today)
    if lift is None:
        return payload

    lift_date = _as_date(lift.get("date")) or today
    is_today = lift_date == today
    level = str(lift.get("effort_level") or "").strip().lower()
    allow_progress = level in _PROGRESS_LEVELS
    # "Last time" means before this lift. Once today's session is logged it
    # must not become its own evidence and turn the card into next week's.
    earlier = [w for w in workouts if isinstance(w, dict)
               and (_as_date(w.get("start_time"), tz) or lift_date) < lift_date] \
        if isinstance(workouts, (list, tuple)) else []
    history = index_history(earlier, tz=tz)
    titles = dict(template_titles or {})
    for entry in history.values():
        if entry.get("exercise_template_id") and entry.get("title"):
            titles.setdefault(entry["exercise_template_id"], entry["title"])
    day = split_day_for(lift, split_days)

    exercises = []
    for planned in planned_exercises(lift, split_days, titles):
        target = target_for(planned, match_history(planned, history),
                            today=today, allow_progress=allow_progress,
                            history_available=bool(hevy_connected))
        exercises.append({
            "title": planned["title"],
            "sets": planned["sets"],
            "reps": planned["reps"],
            "reps_label": planned["reps"],
            "rep_low": planned["rep_low"],
            "rep_high": planned["rep_high"],
            "timed": planned["timed"],
            "rest_seconds": planned["rest_seconds"],
            **target,
        })

    duration = lift.get("duration_min")
    payload.update({
        "has_lift": True,
        "is_today": is_today,
        "lift": {
            "date": lift_date.isoformat(),
            "is_today": is_today,
            "days_until": (lift_date - today).days,
            "weekday": lift_date.strftime("%A"),
            "title": str(lift.get("title") or "Strength"),
            "slot": lift.get("slot"),
            "split_slot": (day or {}).get("slot"),
            "start_time": lift.get("start_time") or None,
            "duration_min": int(duration) if _positive_int(duration) else None,
            "effort_level": level or None,
            "effort_cue": _plain(lift.get("effort_cue")),
            "progression_allowed": allow_progress,
            "hevy_routine_id": lift.get("hevy_routine_id") or None,
            "source": lift.get("source"),
            "completed": bool(is_today and hevy["logged_today"]),
            "exercise_count": len(exercises),
            "exercises": exercises,
        },
    })
    return payload
