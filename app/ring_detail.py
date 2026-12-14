"""Click-through breakdowns for the Today rings.

Each ring (recovery, sleep, strain, training, event readiness) returns a common
payload the frontend renders identically:

  {score, unit, label, color, contributors[], stages[], charts[], insight}

- `contributors` — rows: a value, the athlete's own baseline, a delta + trend
  arrow, and/or a Garmin qualifier (POOR/FAIR/GOOD/EXCELLENT).
- `stages`     — a stacked bar (sleep stages, or time-in-HR-zones for strain).
- `charts`     — small trend charts (bars/line) over the last week or two.
- `detail`     — the same facts as plain named fields, for the detail screens
  (Sleep, Readiness, Training) that lay them out as stat cards and chips.

Everything is real Garmin data or transparently derived from it. Missing values
are passed through as null — never fabricated. A sheet opened from a ring shows
the number the ring showed: both read the same freshness-checked inputs.
"""
from __future__ import annotations

import datetime
from typing import Any

from . import config, db, garmin_source, rings

_safe = garmin_source._safe

# Garmin sleep qualifiers → a 0..1 "goodness" for coloring/bar fill.
_QUAL = {"POOR": 0.25, "FAIR": 0.5, "GOOD": 0.8, "EXCELLENT": 1.0}

_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _trend(delta: float | None) -> str:
    if delta is None or abs(delta) < 1e-9:
        return "flat"
    return "up" if delta > 0 else "down"


def _contrib(label: str, icon: str, value: Any, *, baseline: float | None = None,
             higher_better: bool = True, unit: str = "", qualifier: str | None = None,
             pct: float | None = None, fmt: str | None = None) -> dict[str, Any]:
    """One contributor row. `delta`/`good` computed vs baseline when both present.

    `icon` is kept in the shape for older clients and is always empty: the app
    shows no emoji.
    """
    delta = None
    good = None
    if isinstance(value, (int, float)) and isinstance(baseline, (int, float)):
        delta = round(value - baseline, 1)
        good = (delta >= 0) if higher_better else (delta <= 0)
    return {
        "label": label, "icon": "",
        "value": value, "unit": unit, "fmt": fmt,
        "baseline": baseline, "delta": delta,
        "trend": _trend(delta), "good": good,
        "qualifier": qualifier,
        "pct": pct if pct is not None else (_QUAL.get(qualifier or "") and _QUAL[qualifier] * 100),
    }


def _col(rows: list[dict], col: str) -> list[tuple[str, float]]:
    return [(r["date"], r[col]) for r in rows
            if isinstance(r.get(col), (int, float)) and r[col] is not None]


def _baseline_of(rows: list[dict], col: str, today: str) -> float | None:
    past = [v for d, v in _col(rows, col) if d != today]
    return round(sum(past) / len(past), 1) if len(past) >= 5 else None


def _series(rows: list[dict], col: str, days: int = 7) -> list[dict[str, Any]]:
    """Last `days` daily points for a wellness column (for a trend chart)."""
    vals = dict(_col(rows, col))
    today = config.local_today()
    out = []
    for i in range(days - 1, -1, -1):
        d = (today - datetime.timedelta(days=i))
        iso = d.isoformat()
        v = vals.get(iso)
        out.append({"label": _WEEKDAYS[d.weekday()], "date": iso, "value": v})
    return out


def _recovery_color(score: float | None) -> str:
    """A stronger score draws darker. The number carries the meaning; the shade
    only separates bars."""
    if not isinstance(score, (int, float)):
        return "var(--g4)"
    return "var(--ink)" if score >= 66 else "var(--g2)" if score >= 34 else "var(--g3)"


def _hm(minutes: Any) -> str | None:
    if not isinstance(minutes, (int, float)) or isinstance(minutes, bool) or minutes <= 0:
        return None
    whole = int(round(minutes))
    return f"{whole // 60} h {whole % 60:02d}"


def _rounded(value: Any, places: int = 0) -> float | int | None:
    """A number ready to print, or None. The page prints what it is given."""
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value != value:
        return None
    return round(value, places) if places else round(value)


# --- Recovery / Readiness -----------------------------------------------------
def _load_label(ratio: Any) -> str | None:
    if not isinstance(ratio, (int, float)) or isinstance(ratio, bool):
        return None
    return "Low" if ratio < 0.8 else "High" if ratio > 1.3 else "Steady"


def _hrv_week(rows: list[dict], today: str, tonight: Any) -> list[dict[str, Any]]:
    """Seven nights of HRV, oldest first, today last. A missing night is null."""
    reader = getattr(garmin_source, "get_hrv_series", None)
    points = None
    if callable(reader):
        series = _safe(lambda: reader(7, tonight=tonight))
        if isinstance(series, dict) and isinstance(series.get("points"), list):
            points = [{"date": p.get("date"), "value": p.get("hrv_ms")}
                      for p in series["points"] if isinstance(p, dict) and p.get("date")]
    if not points:
        points = [{"date": p["date"], "value": p["value"]} for p in _series(rows, "hrv_ms", 7)]
        if points and points[-1]["date"] == today and points[-1]["value"] is None \
                and isinstance(tonight, (int, float)):
            points[-1]["value"] = tonight
    for point in points:
        try:
            day = datetime.date.fromisoformat(str(point["date"]))
            point["label"] = _WEEKDAYS[day.weekday()]
        except ValueError:
            point["label"] = ""
    return points


def _recovery() -> dict[str, Any]:
    rd = _safe(garmin_source.get_readiness) or {}
    raw_tl = _safe(garmin_source.get_training_load) or {}
    recent = _safe(lambda: garmin_source.get_recent_load(14)) or {}
    rd, checked_tl = garmin_source.reconcile_freshness(rd, raw_tl, recent)
    tl = garmin_source.current_training_load(checked_tl)
    rows = _safe(lambda: db.get_wellness(60)) or []
    today = config.local_today().isoformat()

    tr = (rd.get("training_readiness") or {})      # morning recovery (stable)
    cur = (rd.get("current_readiness") or {})       # live, post-exercise
    # The ring shows the morning score only when Garmin dated it today. The
    # sheet follows the same rule and keeps the older figure as "last known".
    last_known = tr.get("score")
    score = last_known if (tr.get("freshness") or {}).get("is_current") is True else None
    hrv = (rd.get("hrv") or {})
    sleep = (rd.get("sleep") or {})
    bb = (rd.get("body_battery") or {})
    stress = (rd.get("stress") or {})
    resp = _safe(lambda: garmin_source.get_client().get_respiration_data(today)) or {}

    hrv_ms = hrv.get("last_night_ms")
    hrv_base = _baseline_of(rows, "hrv_ms", today)
    rhr = rd.get("resting_hr_bpm")
    rhr_base = _baseline_of(rows, "rhr_bpm", today)

    contributors = [
        _contrib("Heart rate variability", "", hrv_ms,
                 baseline=hrv.get("weekly_ms") or hrv_base,
                 higher_better=True, unit="ms"),
        _contrib("Resting heart rate", "", rhr,
                 baseline=rhr_base, higher_better=False, unit="bpm"),
        _contrib("Respiratory rate", "", resp.get("avgSleepRespirationValue"),
                 higher_better=False, unit="rpm"),
        _contrib("Sleep score", "", sleep.get("score"),
                 baseline=_baseline_of(rows, "sleep_score", today), higher_better=True, unit="/100"),
        _contrib("Body battery", "", bb.get("current"),
                 baseline=_baseline_of(rows, "body_battery", today), higher_better=True, unit="/100"),
        _contrib("Stress (avg)", "", stress.get("avg"),
                 baseline=_baseline_of(rows, "stress", today), higher_better=False, unit="/100"),
    ]

    ready_series = _series(rows, "readiness_score", 7)
    for p in ready_series:
        p["color"] = _recovery_color(p["value"])
    hrv_week = _hrv_week(rows, today, hrv_ms)

    charts = [
        {"kind": "bars", "title": "Readiness, last 7 days", "unit": "/100", "max": 100, "points": ready_series},
        {"kind": "line", "title": "HRV, last 7 days", "unit": "ms", "points": hrv_week},
        {"kind": "line", "title": "Resting HR, last 7 days", "unit": "bpm", "points": _series(rows, "rhr_bpm", 7)},
    ]

    # Show the live post-exercise readiness explicitly so there's no confusion
    # between "how recovered you woke up" (the ring) and "right now".
    cur_score = cur.get("score")
    cur_current = (cur.get("freshness") or {}).get("is_current") is True
    show_now = cur_current and isinstance(cur_score, (int, float)) and cur_score != score
    if show_now:
        contributors.insert(0, _contrib(
            "Current readiness (now)", "", cur_score, baseline=score, higher_better=True, unit="/100",
            fmt=(f"morning recovery was {score}" if score is not None else None)))

    label = (tr.get("level") or "—").title()
    if show_now and score is not None:
        label = f"Woke {label} ({score}), now {cur_score}"

    from . import event_readiness, suggest
    signal = _safe(lambda: suggest._readiness_signal(rd)) or {
        "level": "unknown", "reason": "readiness data unavailable", "downregulate": False}
    sentence = rings.readiness_sentence(signal)
    pmc = (event_readiness.slow_inputs().get("pmc") or {})
    form = (pmc.get("current") or {}) if isinstance(pmc, dict) else {}
    sleep_now = rings.sleep_block(sleep)
    ratio = tl.get("load_ratio")

    def pct_delta(value: Any, base: Any) -> int | None:
        if isinstance(value, (int, float)) and isinstance(base, (int, float)) and base:
            return round((value - base) / base * 100)
        return None

    detail = {
        "score": score,
        "level": (tr.get("level") or "").title() or None,
        "last_known_score": last_known,
        "as_of": tr.get("as_of"),
        "hrv": {"ms": hrv_ms, "baseline_ms": hrv_base, "weekly_ms": hrv.get("weekly_ms"),
                "balanced_low_ms": hrv.get("baseline_low_ms"),
                "balanced_high_ms": hrv.get("baseline_high_ms"),
                "status": (str(hrv.get("status")).title() if hrv.get("status") else None),
                "delta_pct": pct_delta(hrv_ms, hrv_base)},
        "resting_hr": {"bpm": rhr, "baseline_bpm": rhr_base,
                       "delta_bpm": (round(rhr - rhr_base, 1)
                                     if isinstance(rhr, (int, float))
                                     and isinstance(rhr_base, (int, float)) else None)},
        "chips": {
            "sleep": {"score": sleep_now["score"], "duration_min": sleep_now["duration_min"],
                      "label": sleep_now["label"] if sleep_now["duration_min"] else None},
            "load": {"acute": _rounded(tl.get("acute_load")),
                     "chronic": _rounded(tl.get("chronic_load")),
                     "ratio": _rounded(ratio, 2), "label": _load_label(ratio)},
            "form": {"tsb": form.get("tsb"),
                     "label": ((pmc.get("interpretation") or {}).get("band")
                               if isinstance(pmc, dict) else None)},
        },
        "hrv_7d": hrv_week,
        "signal": {"level": signal.get("level"), "reason": signal.get("reason"),
                   "downregulate": bool(signal.get("downregulate"))},
        "sentence": sentence,
    }
    return {
        "name": "recovery", "title": "Readiness",
        "score": score, "unit": "/100", "color": _recovery_color(score),
        "label": label,
        "contributors": contributors, "stages": [], "charts": charts,
        "insight": _recovery_insight(rd, rows, today) or sentence,
        "missing": rd.get("missing"),
        "detail": detail,
    }


def _recovery_insight(rd, rows, today) -> str | None:
    hrv = (rd.get("hrv") or {})
    base = _baseline_of(rows, "hrv_ms", today)
    v = hrv.get("last_night_ms")
    if isinstance(v, (int, float)) and isinstance(base, (int, float)) and base:
        pct = round((v - base) / base * 100)
        if pct >= 8:
            return f"HRV is {pct}% above your recent norm. You are well recovered and ready for hard work."
        if pct <= -8:
            return f"HRV is {abs(pct)}% below your norm, a sign of built-up fatigue or stress. Keep today easy."
    status = (hrv.get("status") or "").title()
    return f"HRV status: {status}." if status and status != "None" else None


# --- Sleep --------------------------------------------------------------------
# The wind-down arithmetic lives beside the sleep block it reads.
wind_down = rings.wind_down
WIND_DOWN_MIN = rings.WIND_DOWN_MIN


def _sleep() -> dict[str, Any]:
    today = config.local_today().isoformat()
    raw = _safe(lambda: garmin_source.get_client().get_sleep_data(today)) or {}
    dto = (raw.get("dailySleepDTO") or {}) if isinstance(raw, dict) else {}
    scores = dto.get("sleepScores") or {}
    rows = _safe(lambda: db.get_wellness(60)) or []

    # One night in named fields (bedtime, need, stage timeline). The same Garmin
    # record as `raw`, which the shared read cache answers without a second call.
    reader = getattr(garmin_source, "get_sleep_detail", None)
    summary = _safe(lambda: reader(today)) if callable(reader) else None
    if not isinstance(summary, dict) or summary.get("hours") is None:
        summary = ((_safe(garmin_source.get_readiness) or {}).get("sleep") or {})
    block = rings.sleep_block(summary)
    timeline = rings.stage_timeline(summary.get("stages"))

    def q(key):  # qualifier for a subscore
        s = scores.get(key) or {}
        return s.get("qualifierKey") if isinstance(s, dict) else None

    def qval(key):
        s = scores.get(key) or {}
        return s.get("value") if isinstance(s, dict) else None

    overall = block["score"]
    duration, need = block["duration_min"], block["need_min"]
    pct_of_need = block["pct_of_need"]
    stage_min = block["stages_min"]

    def hrs(minutes):
        return round(minutes / 60, 2) if minutes else 0

    contributors = [
        _contrib("Hours vs. needed", "",
                 pct_of_need, higher_better=True, unit="%",
                 pct=min(100, pct_of_need) if pct_of_need else None,
                 fmt=(f"{_hm(duration)} slept, {_hm(need)} needed" if duration and need else None)),
        _contrib("Deep sleep", "", qval("deepPercentage"), higher_better=True, unit="%",
                 qualifier=q("deepPercentage")),
        _contrib("REM sleep", "", qval("remPercentage"), higher_better=True, unit="%",
                 qualifier=q("remPercentage")),
        _contrib("Light sleep", "", qval("lightPercentage"), higher_better=True, unit="%",
                 qualifier=q("lightPercentage")),
        _contrib("Restfulness", "", None, qualifier=q("restlessness"), pct=(_QUAL.get(q("restlessness") or "") or 0) * 100),
        _contrib("Sleep stress", "", dto.get("avgSleepStress"), higher_better=False, unit="",
                 qualifier=q("stress")),
    ]

    stages = [
        {"label": "Deep", "hours": hrs(stage_min["deep"]), "color": "var(--ink)"},
        {"label": "REM", "hours": hrs(stage_min["rem"]), "color": "var(--g2)"},
        {"label": "Light", "hours": hrs(stage_min["light"]), "color": "var(--g3)"},
        {"label": "Awake", "hours": hrs(stage_min["awake"]), "color": "var(--g4)"},
    ]

    hours_series = _series(rows, "sleep_h", 7)
    score_series = _series(rows, "sleep_score", 7)
    charts = [
        {"kind": "bars", "title": "Hours of sleep, last 7 days", "unit": "h", "points": hours_series},
        {"kind": "bars", "title": "Sleep score, last 7 days", "unit": "/100", "max": 100, "points": score_series},
    ]

    resp = _safe(lambda: garmin_source.get_client().get_respiration_data(today)) or {}
    detail = {
        **{k: v for k, v in block.items() if k not in ("label", "avg_overnight_hrv_ms")},
        "deep_min": stage_min["deep"], "rem_min": stage_min["rem"],
        "light_min": stage_min["light"], "awake_min": stage_min["awake"],
        "stage_timeline": timeline,
        "hours_7d": hours_series,
        "wind_down": wind_down(block),
    }
    return {
        "name": "sleep", "title": "Sleep",
        "score": overall, "unit": "/100", "color": "var(--ink)",
        "label": block["label"],
        "contributors": contributors, "stages": stages, "charts": charts,
        "insight": _sleep_insight(duration, need),
        "respiratory_rate": resp.get("avgSleepRespirationValue"),
        "detail": detail,
    }


def _sleep_insight(duration_min, need_min) -> str | None:
    """Time asleep against Garmin's sleep need for the night, in plain words."""
    if not duration_min or not need_min:
        return None
    gap = need_min - duration_min
    if gap >= 45:
        return (f"You came up about {_hm(gap) if gap >= 60 else f'{int(gap)} min'} short of "
                "your sleep need. Expect that to weigh on recovery today.")
    if gap <= 5:
        return "You met your sleep need. A strong base for today's training."
    return f"You were {int(gap)} min short of your sleep need. Close enough to train as planned."


# --- Day strain ---------------------------------------------------------------
def _strain() -> dict[str, Any]:
    # No client is a day with nothing read, not a failed sheet.
    c = _safe(garmin_source.get_client)
    today = config.local_today().isoformat()
    load14 = _safe(lambda: garmin_source.get_recent_load(14)) or {}
    # The ring scores against load that Garmin has recalculated since the last
    # workout. Reuse the ring's own figure; otherwise apply the same check.
    strain = rings.cached_block("strain")
    if not isinstance(strain, dict):
        raw_tl = _safe(garmin_source.get_training_load) or {}
        _, checked = garmin_source.reconcile_freshness({}, raw_tl, load14)
        chronic = garmin_source.current_training_load(checked).get("chronic_load")
        strain = rings.day_strain(c, today, chronic)
    inp = strain.get("inputs", {})

    daily = inp.get("daily_average_load") or round(rings.daily_average_load(None))
    step_goal = inp.get("step_goal") or 10000
    full_day = daily * rings.STRAIN_FULL_DAY_MULTIPLE
    contributors = [
        _contrib("Training load today", "", inp.get("training_load_today"), unit="",
                 pct=min(100, (inp.get("training_load_today", 0) / full_day) * 100) if full_day else None,
                 fmt=f"an average day is about {round(daily)}"),
        _contrib("Intensity minutes", "", inp.get("intensity_min"), unit="min",
                 pct=min(100, (inp.get("intensity_min", 0) / 90) * 100)),
        _contrib("Steps", "", inp.get("steps"), unit="",
                 pct=min(100, (inp.get("steps", 0) / max(step_goal, 1)) * 100),
                 fmt=f"goal {step_goal:,}"),
        _contrib("Active calories", "", inp.get("active_kcal"), unit="kcal",
                 pct=min(100, (inp.get("active_kcal", 0) / 700) * 100)),
        _contrib("Floors climbed", "", inp.get("floors"), unit=""),
    ]

    # Time in HR zones — aggregate today's activities.
    zones = _todays_zones(c, today)
    stages = zones

    # 14-day daily training load bars.
    by_day: dict[str, float] = {}
    for a in (load14.get("activities") or []):
        by_day[a.get("date")] = by_day.get(a.get("date"), 0) + (a.get("load") or 0)
    tdate = config.local_today()
    load_points = []
    for i in range(13, -1, -1):
        d = tdate - datetime.timedelta(days=i)
        load_points.append({"label": ["M", "T", "W", "T", "F", "S", "S"][d.weekday()],
                            "date": d.isoformat(), "value": round(by_day.get(d.isoformat(), 0))})
    charts = [{"kind": "bars", "title": "Training load, last 14 days", "unit": "", "points": load_points}]

    return {
        "name": "strain", "title": "Day strain",
        "score": strain.get("score"), "unit": "/100", "color": "var(--ink)",
        "label": strain.get("label"),
        "contributors": contributors, "stages": stages, "charts": charts,
        "insight": _strain_insight(strain, zones),
    }


_ZONE_META = [("Zone 1", "var(--g4)"), ("Zone 2", "var(--g3)"), ("Zone 3", "var(--g2)"),
              ("Zone 4", "var(--ink2)"), ("Zone 5", "var(--ink)")]


def _todays_zones(c, today: str) -> list[dict[str, Any]]:
    """Sum time-in-HR-zone across today's activities."""
    acts = _safe(lambda: garmin_source.get_recent_load(2)) or {}
    ids = [a.get("activity_id") for a in (acts.get("activities") or [])
           if (a.get("date") or "") == today and a.get("activity_id")]
    totals = [0.0] * 5
    for aid in ids:
        z = _safe(lambda a=aid: c.get_activity_hr_in_timezones(a)) or []
        for row in z:
            n = row.get("zoneNumber")
            if isinstance(n, int) and 1 <= n <= 5:
                totals[n - 1] += (row.get("secsInZone") or 0)
    if not any(totals):
        return []
    return [{"label": _ZONE_META[i][0], "hours": round(totals[i] / 3600, 2), "color": _ZONE_META[i][1]}
            for i in range(5)]


def _strain_insight(strain, zones) -> str | None:
    if not zones:
        return "No heart-rate training recorded today yet. Strain so far is daily movement: steps and calories."
    hard = sum(z["hours"] for z in zones[2:])  # Z3+
    if hard >= 0.5:
        return f"{round(hard,1)} h in Zone 3 and above today. That is real load, so fuel and recover for it."
    return "Today's training sat mostly in the easy aerobic zones. Good for base and recovery."


# --- This week's training -----------------------------------------------------
def _training() -> dict[str, Any]:
    """This week's planned against done, in the common ring shape."""
    from . import compliance
    week = compliance.week_view()
    if week.get("error"):
        return {"error": "this week's training could not be read", "available": False}
    minutes, sessions = week["minutes"], week["sessions"]
    names = {"swim": "Swim", "bike": "Bike", "run": "Run", "lift": "Lift"}
    contributors = []
    for row in week["by_sport"]:
        planned, done = row["planned_min"], row["done_min"]
        contributors.append(_contrib(
            names[row["sport"]], "", round(done / 60, 1), unit="h",
            pct=min(100, round(100 * done / planned)) if planned else None,
            fmt=(f"{_hm(planned)} planned" if planned else "nothing planned")))
    planned_sessions = sessions["planned"]
    label = (f"{sessions['done']} of {planned_sessions} sessions this week"
             if planned_sessions else "No sessions planned this week")
    if not week["has_plan"]:
        insight = "No plan is stored for this week."
    elif not week["activities_ok"]:
        insight = "Activities could not be read, so nothing is shown as missed."
    elif sessions["missed"]:
        insight = (f"{sessions['missed']} planned "
                   f"{'session' if sessions['missed'] == 1 else 'sessions'} missed so far this week.")
    else:
        insight = "Nothing missed so far this week."
    return {
        "name": "training", "title": "Training",
        "score": minutes["pct"], "unit": "%", "color": "var(--ink)",
        "label": label,
        "contributors": contributors, "stages": [], "charts": [],
        "insight": insight,
        "detail": week,
    }


# --- Event readiness ----------------------------------------------------------
def _event_ready_v2(result: dict[str, Any], days_left: Any) -> dict[str, Any]:
    """The 70.3 sheet: one row per scored part, each with its own sentence."""
    components = result.get("components") or {}
    order = result.get("component_order") or list(components)
    contributors, points = [], []
    for name in order:
        part = components.get(name) or {}
        score = part.get("score")
        contributors.append(_contrib(
            part.get("label") or name.title(), "", score, unit="/100", higher_better=True,
            pct=score if isinstance(score, (int, float)) else None,
            fmt=part.get("sentence")))
        if part.get("has_data") and isinstance(score, (int, float)):
            points.append({"label": part.get("label") or name.title(), "value": score,
                           "color": "var(--ink)"})
    charts = [{"kind": "bars", "title": "Where each part stands", "unit": "/100",
               "max": 100, "points": points}] if points else []
    label = result.get("event_label") or "Race"
    days = days_left if isinstance(days_left, int) else None
    return {
        "name": "event_ready", "title": f"{label} readiness",
        "score": result.get("score"), "unit": "/100", "color": "var(--ink)",
        "label": (f"{result.get('label')}, {days} days out" if days is not None
                  else str(result.get("label") or "")),
        "contributors": contributors, "stages": [], "charts": charts,
        "insight": result.get("limiter_note"),
        "version": 2,
        "components": components,
        "component_order": order,
        "limiter": result.get("limiter"),
        "phase": result.get("phase"),
        "weeks_out": result.get("weeks_out"),
        "days_left": days,
        "basis": result.get("basis"),
    }


def _event_ready() -> dict[str, Any]:
    """Readiness for the persisted active event, scored from its own demands."""
    # The sheet shows the ring's number: reuse what Today last drew, and when
    # that is too old score from the same freshness-checked inputs.
    result = rings.cached_block("event_ready")
    ring_readiness = rings.cached_block("readiness")
    if isinstance(result, dict) and isinstance(ring_readiness, dict):
        tr_score = ring_readiness.get("score")
    else:
        inputs = rings.decision_inputs()
        result = rings.event_ready_now(inputs)
        tr_score = inputs["readiness_score"]
    race = _safe(config.race_phase) or {}
    if not result.get("available"):
        return {"error": result.get("reason") or "race readiness is unavailable",
                "available": False, "components": {}}
    if result.get("version") == 2:
        return _event_ready_v2(result, result.get("days_left", race.get("days_remaining")))

    comp = result.get("components", {})
    contributors = []
    for name in ("swim", "bike", "run"):
        block = comp.get(name)
        if not block:
            continue
        contributors.append(_contrib(
            f"{name.title()} volume", "", block.get("km_14d"), unit="km",
            higher_better=True, pct=block.get("pct"),
            fmt=f"target {block.get('target')} km / 14 d"
                + (", the lowest of the three"
                   if name == result.get("lowest_volume_bucket") else "")))

    long_run = comp.get("long_run")
    if long_run:
        contributors.append(_contrib(
            "Longest run", "", long_run.get("longest_km"), unit="km",
            higher_better=True, pct=long_run.get("pct"),
            fmt=(f"this distance asks for {long_run.get('target')} km"
                 if long_run.get("longest_km") is not None
                 else "no run history available")))

    load_block = comp.get("load_balance") or {}
    contributors.append(_contrib("Load balance (ACWR)", "", load_block.get("acwr"),
                                 unit="", pct=load_block.get("pct"),
                                 fmt="sweet spot 0.8-1.3"))
    contributors.append(_contrib("Readiness", "", tr_score, unit="/100",
                                 higher_better=True,
                                 pct=tr_score if isinstance(tr_score, (int, float)) else None))

    points = []
    for name in ("swim", "bike", "run"):
        block = comp.get(name)
        if not block:
            continue
        points.append({"label": name.title(), "value": block.get("pct") or 0,
                       "color": "var(--ink)",
                       "sub": f"{block.get('km_14d')}/{block.get('target')} km"})
    if long_run and long_run.get("pct") is not None:
        points.append({"label": "Long run", "value": long_run.get("pct") or 0,
                       "color": "var(--g2)",
                       "sub": f"{long_run.get('longest_km')}/{long_run.get('target')} km"})
    charts = [{"kind": "bars", "title": "Preparedness vs target", "unit": "%",
               "max": 100, "points": points}] if points else []

    label = result.get("event_label") or "Race"
    days = race.get("days_remaining")
    return {
        "name": "event_ready", "title": f"{label} readiness",
        "score": result.get("score"), "unit": "/100", "color": "var(--ink)",
        "label": (f"{result.get('label')}, {days} days out" if isinstance(days, int)
                  else str(result.get("label") or "")),
        "contributors": contributors, "stages": [], "charts": charts,
        # The limiter is the most useful sentence on the sheet: it says why the
        # number is what it is, rather than leaving the athlete to infer it.
        "insight": result.get("limiter_note"),
        "version": 1,
        "components": comp,
    }

_BUILDERS = {"recovery": _recovery, "readiness": _recovery, "sleep": _sleep,
             "strain": _strain, "training": _training,
             # Legacy route alias; the returned content is always event-aware.
             "t100": _event_ready, "event_ready": _event_ready}


def get_detail(name: str) -> dict[str, Any]:
    fn = _BUILDERS.get((name or "").lower())
    if not fn:
        return {"error": f"unknown ring '{name}'"}
    return fn()
