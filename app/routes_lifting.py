"""Lifting tab routes that live outside ``main.py``.

``GET /api/lifting/today`` is the whole of the simple Lifting tab's first
card: today's lift (or the next one) with a target weight per exercise. The
decision logic is in ``lift_targets``; this module only gathers its inputs.
"""
from __future__ import annotations

import datetime
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from . import config, db, hevy_connector, lift_targets, lifting_split

router = APIRouter()

_NO_STORE = {"Cache-Control": "no-store"}


def _split_days() -> list[dict[str, Any]]:
    """The stored split, else the default. Never raises."""
    try:
        stored = db.get_lifting_split()
    except Exception:  # noqa: BLE001 - the default split still answers the tab
        stored = None
    days = (stored or {}).get("days") or lifting_split.DEFAULT_SPLIT
    return [dict(day) for day in days if isinstance(day, dict)]


def _template_titles() -> dict[str, str]:
    """Names for routine exercises, from caches only. No request is made."""
    titles: dict[str, str] = {}
    for reader in (hevy_connector.catalog_names, hevy_connector.known_exercises):
        try:
            titles.update(reader()[0])
        except Exception:  # noqa: BLE001 - a missing name is not a failed tab
            continue
    return titles


def _name_routine_exercises(lift: Any, titles: dict[str, str], workouts: list[Any]) -> None:
    """Fill in names for a stored routine's exercises that no cache knows.

    A routine keeps template ids only. Ids the athlete has logged are named by
    his history, and the cached catalogue covers most of the rest. Only when
    one is still unnamed is the catalogue read, so a seeded lift (no routine)
    never costs a request.
    """
    routine = lift.get("routine") if isinstance(lift, dict) else None
    if not isinstance(routine, dict):
        return
    wanted = {str(e.get("exercise_template_id")) for e in routine.get("exercises") or []
              if isinstance(e, dict) and e.get("exercise_template_id")}
    logged = {str(e.get("exercise_template_id")) for w in workouts if isinstance(w, dict)
              for e in w.get("exercises") or []
              if isinstance(e, dict) and e.get("exercise_template_id") and e.get("title")}
    if not wanted - logged - set(titles):
        return
    try:
        for template in hevy_connector.connector().all_exercise_templates():
            if isinstance(template, dict) and template.get("id") and template.get("title"):
                titles.setdefault(str(template["id"]), str(template["title"]))
    except Exception:  # noqa: BLE001 - an unnamed row still shows its sets and reps
        return


def gather(today: datetime.date | None = None) -> dict[str, Any]:
    """Read the plan, the split and Hevy, then build the payload.

    Each source is read on its own. A Hevy outage still returns the planned
    lift, with every target reading "Set in Hevy" and the reason in ``hevy``.
    """
    today = today or config.local_today()
    end = today + datetime.timedelta(days=lift_targets.LOOKAHEAD_DAYS)
    plan_error = None
    try:
        lifts = db.get_plan_strength_range(today.isoformat(), end.isoformat())
    except Exception as exc:  # noqa: BLE001
        lifts, plan_error = [], f"{type(exc).__name__}: {exc}"

    connected, reason, workouts = False, None, []
    try:
        state = hevy_connector.status()
        connected = bool(state.get("connected"))
        reason = state.get("reason")
        if connected:
            workouts = hevy_connector.all_workouts()
    except Exception as exc:  # noqa: BLE001 - the plan still renders without Hevy
        connected, reason, workouts = False, f"Hevy could not be read ({type(exc).__name__})", []

    titles = _template_titles() if connected else {}
    if connected:
        _name_routine_exercises(lift_targets.pick_lift(lifts, today), titles, workouts)
    payload = lift_targets.build_today(
        today=today, lifts=lifts, split_days=_split_days(), workouts=workouts,
        template_titles=titles,
        hevy_connected=connected, hevy_reason=reason, tz=config.local_tz(),
    )
    payload["plan_error"] = plan_error
    return payload


@router.get("/api/lifting/today")
def lifting_today() -> JSONResponse:
    """Today's lift, or the next planned one, with a target weight per exercise."""
    try:
        return JSONResponse(gather(), headers=_NO_STORE)
    except Exception as exc:  # noqa: BLE001 - the tab shows the reason, not a blank
        return JSONResponse(
            {"error": f"{type(exc).__name__}: {exc}", "has_lift": False, "lift": None,
             "unit": "lb"},
            status_code=500, headers=_NO_STORE)
