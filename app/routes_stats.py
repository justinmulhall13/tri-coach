"""Stats tab routes that live outside ``main.py``.

``GET /api/stats/sports`` returns the Swim, Bike, Run and Lift sections and the
overall block in one response. All of the arithmetic is in ``sport_stats``.
"""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from . import sport_stats

router = APIRouter()

_NO_STORE = {"Cache-Control": "no-store"}


@router.get("/api/stats/sports")
def stats_sports(weeks: int = sport_stats.DEFAULT_WEEKS, refresh: int = 0) -> JSONResponse:
    """Per-sport statistics for the last ``weeks`` Monday weeks (4 to 26).

    Always answers 200 with the full shape when the request is valid. A source
    that could not be read is named in ``sources`` and in its section's
    ``error``; the other sections are unaffected.
    """
    try:
        return JSONResponse(sport_stats.get(weeks, refresh=bool(refresh)), headers=_NO_STORE)
    except Exception as exc:  # noqa: BLE001 - last resort; ``collect`` isolates sources
        return JSONResponse({"error": f"{type(exc).__name__}: {exc}"},
                            status_code=500, headers=_NO_STORE)
