"""Plan adherence routes.

``GET /api/compliance``       planned against done for the last N full weeks.
``GET /api/compliance/week``  one Monday-to-Sunday week for the Training screen.

All of the arithmetic is in ``compliance``; these only parse the query.
"""
from __future__ import annotations

import datetime

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from . import compliance

router = APIRouter()

_NO_STORE = {"Cache-Control": "no-store"}


@router.get("/api/compliance")
def compliance_report(weeks: int = 4) -> JSONResponse:
    """Planned against done for the last ``weeks`` full weeks (1 to 6) plus
    this week so far. Always 200 with the full shape unless the plan store
    itself could not be read, which is a 500 with ``error``."""
    weeks = max(1, min(int(weeks), compliance.MAX_WEEKS))
    result = compliance.report(weeks)
    return JSONResponse(result, status_code=500 if result.get("error") else 200,
                        headers=_NO_STORE)


@router.get("/api/compliance/week")
def compliance_week(start: str | None = None) -> JSONResponse:
    """One week. ``start`` is any date in the week as YYYY-MM-DD; the week
    shown is the Monday-to-Sunday week holding it. Default: the current week."""
    if start is not None and start != "":
        try:
            datetime.date.fromisoformat(start)
        except ValueError:
            return JSONResponse({"error": "start must be a date written YYYY-MM-DD"},
                                status_code=400, headers=_NO_STORE)
    result = compliance.week_view(start or None)
    return JSONResponse(result, status_code=500 if result.get("error") else 200,
                        headers=_NO_STORE)
