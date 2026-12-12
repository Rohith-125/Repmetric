"""Pure-Python analytics for IronMetrics (stdlib only: statistics, datetime, collections).

All public functions return JSON-serializable dicts/lists. Time windows are anchored to the
latest logged date in the database (not today), so seeded demo data always produces output.
"""
from __future__ import annotations

from datetime import date, timedelta
from statistics import fmean
from typing import Any

from sqlalchemy import func

from models import DailyMetric, Workout, WorkoutSet, db

MAX_E1RM_REPS = 10          # sets above this are excluded from peak e1RM curves
SMA_WINDOW_DAYS = 7
ROLLING_WEEKS = 3
PLATEAU_THRESHOLD_PCT = 0.5


# --------------------------------------------------------------------------- helpers
def _col(model: type, *names: str) -> Any:
    """Return the first existing column attribute, so this module works with both the
    current models.py (`steps`, `exercise`) and the spec schema (`step_count`, `exercise_name`)."""
    for name in names:
        if hasattr(model, name):
            return getattr(model, name)
    raise AttributeError(f"{model.__name__} has none of the columns {names}")


def epley_e1rm(weight_kg: float | None, reps: int | None) -> float | None:
    """Epley e1RM rounded to 2 dp; a single rep is returned as-is. None for invalid input."""
    if weight_kg is None or reps is None or reps < 1 or weight_kg <= 0:
        return None
    if reps == 1:
        return round(float(weight_kg), 2)
    return round(weight_kg * (1 + reps / 30.0), 2)


def _round(value: float | None, ndigits: int = 2) -> float | None:
    return round(value, ndigits) if value is not None else None


def _trailing_mean(series: dict[date, float | None], day: date, window: int) -> float | None:
    """Mean of non-None values in the calendar window [day - window + 1, day]."""
    values = [
        v for i in range(window)
        if (v := series.get(day - timedelta(days=i))) is not None
    ]
    return fmean(values) if values else None


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())  # ISO weeks start on Monday


def _iso_week_label(monday: date) -> str:
    year, week, _ = monday.isocalendar()
    return f"{year}-W{week:02d}"


# --------------------------------------------------------------------------- daily trends
def get_daily_trends(days: int = 60) -> list[dict[str, Any]]:
    """Chronological daily records with 7-day SMAs for body weight and steps.

    The SMA uses whatever values exist in the trailing 7 calendar days (missing days and
    None values are skipped); it is None only when the whole window is empty.
    """
    if days < 1:
        return []

    steps_col = _col(DailyMetric, "step_count", "steps")
    end: date | None = db.session.query(func.max(DailyMetric.date)).scalar()
    if end is None:
        return []

    start = end - timedelta(days=days - 1)
    lookback = start - timedelta(days=SMA_WINDOW_DAYS - 1)  # so the first SMAs are full

    rows = (
        db.session.query(DailyMetric.date, DailyMetric.body_weight_kg, steps_col)
        .filter(DailyMetric.date.between(lookback, end))
        .order_by(DailyMetric.date)
        .all()
    )
    weights = {d: w for d, w, _ in rows}
    steps = {d: s for d, _, s in rows}

    trends: list[dict[str, Any]] = []
    for d, weight, step_count in rows:
        if d < start:
            continue
        steps_sma = _trailing_mean(steps, d, SMA_WINDOW_DAYS)
        trends.append({
            "date": d.isoformat(),
            "body_weight_kg": weight,
            "weight_7d_sma": _round(_trailing_mean(weights, d, SMA_WINDOW_DAYS)),
            "step_count": step_count,
            "steps_7d_sma": round(steps_sma) if steps_sma is not None else None,
        })
    return trends


# --------------------------------------------------------------------------- progression
def _plateau_alert(
    weekly: dict[date, dict[str, Any]], rolling: dict[date, float]
) -> dict[str, Any]:
    """Compare the 3-week rolling average across the latest 3 consecutive ISO weeks.

    Plateau = every one of those weeks has >= 1 session AND the rolling average rose by
    less than 0.5% from the first to the last of them (a decline also counts as no progress).
    """
    alert: dict[str, Any] = {
        "is_plateaued": False,
        "pct_change": None,
        "threshold_pct": PLATEAU_THRESHOLD_PCT,
        "weeks_evaluated": [],
        "rolling_avg_start": None,
        "rolling_avg_end": None,
        "message": "",
    }
    if not weekly:
        alert["message"] = "No qualifying sets (reps <= 10) in the selected window."
        return alert

    latest = max(weekly)
    span = [latest - timedelta(weeks=k) for k in reversed(range(ROLLING_WEEKS))]
    alert["weeks_evaluated"] = [_iso_week_label(m) for m in span]

    if any(weekly.get(m, {}).get("sessions", 0) < 1 for m in span):
        alert["message"] = (
            f"Insufficient data: need at least 1 session in each of the last "
            f"{ROLLING_WEEKS} consecutive weeks."
        )
        return alert

    base, current = rolling[span[0]], rolling[span[-1]]
    pct = (current - base) / base * 100 if base else 0.0
    plateaued = pct < PLATEAU_THRESHOLD_PCT

    alert.update(
        is_plateaued=plateaued,
        pct_change=round(pct, 2),
        rolling_avg_start=round(base, 2),
        rolling_avg_end=round(current, 2),
        message=(
            f"Plateau: 3-week avg e1RM changed {pct:+.2f}% over "
            f"{ROLLING_WEEKS} consecutive weeks (< {PLATEAU_THRESHOLD_PCT}%)."
            if plateaued
            else f"Progressing: 3-week avg e1RM up {pct:+.2f}% over {ROLLING_WEEKS} weeks."
        ),
    )
    return alert


def get_exercise_progression(exercise_name: str, days: int = 60) -> dict[str, Any]:
    """Session peaks, weekly peaks with a 3-week rolling average, and a plateau alert."""
    result: dict[str, Any] = {
        "exercise": exercise_name,
        "sessions": [],
        "weekly_summary": [],
        "plateau_alert": _plateau_alert({}, {}),
    }

    end: date | None = db.session.query(func.max(Workout.date)).scalar()
    if end is None or days < 1:
        return result
    start = end - timedelta(days=days - 1)

    exercise_col = _col(WorkoutSet, "exercise_name", "exercise")
    rows = (
        db.session.query(
            Workout.id, Workout.date,
            WorkoutSet.weight_kg, WorkoutSet.reps, WorkoutSet.calculated_e1rm,
        )
        .join(Workout, WorkoutSet.workout_id == Workout.id)
        .filter(
            func.lower(exercise_col) == exercise_name.strip().lower(),
            WorkoutSet.reps.between(1, MAX_E1RM_REPS),
            Workout.date.between(start, end),
        )
        .order_by(Workout.date, Workout.id)
        .all()
    )

    # Session-level peaks: the top set (highest e1RM) per workout.
    sessions: dict[int, dict[str, Any]] = {}
    for workout_id, d, weight, reps, stored_e1rm in rows:
        e1rm = stored_e1rm or epley_e1rm(weight, reps)
        if e1rm is None:
            continue
        best = sessions.get(workout_id)
        if best is None or e1rm > best["peak_e1rm"]:
            sessions[workout_id] = {
                "date": d, "top_weight_kg": weight, "top_reps": reps, "peak_e1rm": round(e1rm, 2),
            }

    # Weekly peaks keyed by the ISO week's Monday.
    weekly: dict[date, dict[str, Any]] = {}
    for s in sessions.values():
        wk = weekly.setdefault(_week_start(s["date"]), {"peak": 0.0, "sessions": 0})
        wk["peak"] = max(wk["peak"], s["peak_e1rm"])
        wk["sessions"] += 1

    # 3-week rolling average over calendar weeks (weeks with no sessions are skipped).
    rolling: dict[date, float] = {}
    summary: list[dict[str, Any]] = []
    for monday in sorted(weekly):
        window = [
            weekly[m]["peak"] for k in range(ROLLING_WEEKS)
            if (m := monday - timedelta(weeks=k)) in weekly
        ]
        rolling[monday] = fmean(window)
        summary.append({
            "week": _iso_week_label(monday),
            "week_start": monday.isoformat(),
            "sessions": weekly[monday]["sessions"],
            "peak_e1rm": weekly[monday]["peak"],
            "rolling_3w_avg": round(rolling[monday], 2),
            "weeks_in_window": len(window),
        })

    result["sessions"] = [{**s, "date": s["date"].isoformat()} for s in sessions.values()]
    result["weekly_summary"] = summary
    result["plateau_alert"] = _plateau_alert(weekly, rolling)
    return result


# --------------------------------------------------------------------------- manual check
if __name__ == "__main__":
    import json

    from flask import Flask

    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///fitness.db"
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    db.init_app(app)

    with app.app_context():
        print("=== get_daily_trends(14) ===")
        print(json.dumps(get_daily_trends(14), indent=2))

        expected = {"Deadlift": True, "Bench Press": False}
        for name in expected:
            print(f"\n=== get_exercise_progression({name!r}) ===")
            print(json.dumps(get_exercise_progression(name), indent=2))

        print("\n=== Plateau check ===")
        for name, want in expected.items():
            got = get_exercise_progression(name)["plateau_alert"]["is_plateaued"]
            status = "PASS" if got == want else "FAIL"
            print(f"{status}: {name:<12} is_plateaued={got} (expected {want})")
