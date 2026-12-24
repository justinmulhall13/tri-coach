"""Fitness / Fatigue / Form — the Performance Management Chart (Intervals.icu style).

Built from Garmin per-activity training load (an EPOC-based stress score),
summed per day, then run through the classic exponentially-weighted model:

  CTL (Fitness) — 42-day EWMA of daily load; slow-moving, what you've absorbed.
  ATL (Fatigue) — 7-day EWMA; fast-moving, recent stress.
  TSB (Form)    — yesterday's CTL minus yesterday's ATL; freshness / readiness
                  to perform. Positive = fresh/tapered, deeply negative = buried.

Everything is derived from real logged activities. Days with no training count
as 0 load (rest still moves the curves), which is correct for the model.
"""
from __future__ import annotations

import datetime
import math
from typing import Any

from . import baselines, config, garmin_source

CTL_TC = 42   # days
ATL_TC = 7
_CTL_K = 1 - math.exp(-1 / CTL_TC)
_ATL_K = 1 - math.exp(-1 / ATL_TC)

# The model starts from zero, so it has to run for a while before the chart
# begins or the first weeks read as a fitness build that never happened. After
# four time constants the starting error is under 2% of itself, which is the
# warm-up every chart length gets: a 90-day chart pulls 258 days, a 180-day
# chart 348.
WARMUP_DAYS = 4 * CTL_TC
MIN_DAYS = 7
MAX_DAYS = 365


def history_days(days: int) -> int:
    """How far back the load history must reach for a `days`-long chart."""
    return int(days) + WARMUP_DAYS


def _daily_load(days: int) -> tuple[dict[str, float], dict[str, Any]]:
    """ISO date -> summed activity training load over the window, and how far the pull reached."""
    history = garmin_source.activity_history(days)
    out: dict[str, float] = {}
    for a in history["activities"]:
        d = (a.get("startTimeLocal") or "")[:10]
        if not d:
            continue
        load = a.get("activityTrainingLoad")
        if isinstance(load, (int, float)) and not isinstance(load, bool) and load > 0:
            out[d] = out.get(d, 0.0) + float(load)
    return out, {"from": history["from"], "oldest_fetched": history["oldest_fetched"],
                 "complete": history["complete"]}


def _interpret(tsb: float, days_left: int | None) -> dict[str, str]:
    """Plain-language read of current form, race-aware near the taper."""
    if tsb <= -30:
        band, note = "deep fatigue", "You're buried — this is only sustainable briefly. Recover soon."
    elif tsb <= -10:
        band, note = "productive fatigue", "Solid training stress. Fine mid-block; don't live here forever."
    elif tsb < 5:
        band, note = "neutral", "Balanced — building without digging a hole."
    elif tsb < 20:
        band, note = "fresh", "Freshening up. Great for racing, watch for detraining if it's not race week."
    else:
        band, note = "very fresh", "Well tapered — or under-training. Right on race week, too much otherwise."
    if isinstance(days_left, int) and 0 <= days_left <= 14:
        note = ("Race in %d days — you want Form climbing toward roughly +5 to +15 on the day. " % days_left) + note
    return {"band": band, "note": note}


def get_pmc(days: int = 90) -> dict[str, Any]:
    """CTL/ATL/TSB series for the last `days`, plus today's values + read.

    `days` is held to 7..365. The series is always `days + 1` points, the first
    one already warmed up (see `WARMUP_DAYS`). `history` says how far back the
    load data reached; `complete: false` means Garmin's list ran short of the
    warm-up and the early points lean low.
    """
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = 90
    days = max(MIN_DAYS, min(days, MAX_DAYS))
    lookback = history_days(days)
    loads, reach = _daily_load(lookback)
    if not loads:
        return {"error": "no activity training-load data available yet"}

    start = config.local_today() - datetime.timedelta(days=lookback)
    today = config.local_today()
    ctl = atl = 0.0
    series: list[dict[str, Any]] = []
    visible_from = today - datetime.timedelta(days=days)

    d = start
    while d <= today:
        load = loads.get(d.isoformat(), 0.0)
        tsb = ctl - atl                       # form = yesterday's fitness - fatigue
        ctl = ctl + _CTL_K * (load - ctl)
        atl = atl + _ATL_K * (load - atl)
        if d >= visible_from:
            series.append({"date": d.isoformat(), "ctl": round(ctl, 1),
                           "atl": round(atl, 1), "tsb": round(tsb, 1),
                           "load": round(load)})
        d += datetime.timedelta(days=1)

    cur = series[-1]
    # 7-day fitness ramp (CTL change/week) — are you building or bleeding fitness?
    ramp = None
    if len(series) > 7:
        ramp = round(cur["ctl"] - series[-8]["ctl"], 1)

    race = config.race_phase()
    return {
        "days": days,
        # Form over the 28 days before today, for the range bar on Today.
        "form_range": baselines.spread([p["tsb"] for p in series[-29:-1]]),
        "series": series,
        "current": {"ctl": cur["ctl"], "atl": cur["atl"], "tsb": cur["tsb"], "ramp_7d": ramp},
        "interpretation": _interpret(cur["tsb"], race.get("days_remaining")),
        "labels": {"ctl": "Fitness", "atl": "Fatigue", "tsb": "Form"},
        "history": {"warmup_days": WARMUP_DAYS, "lookback_days": lookback, **reach},
    }
