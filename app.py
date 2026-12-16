"""Flask server for IronMetrics: dashboard page and JSON API."""
from __future__ import annotations

import math
from datetime import date
from typing import Any

from flask import Flask, jsonify, render_template, request
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.exceptions import HTTPException

from analytics import epley_e1rm, get_daily_trends, get_exercise_progression
from models import DailyMetric, Workout, WorkoutSet, db

DEFAULT_DAYS = 60
MAX_DAYS = 3650
DEFAULT_EXERCISE = "Deadlift"
RECENT_WORKOUTS_LIMIT = 10

app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///fitness.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
db.init_app(app)

with app.app_context():
    db.create_all()


class ValidationError(ValueError):
    """Bad client input; rendered as a 400 JSON response."""


# --------------------------------------------------------------------------- schema compat
def _field(model: type, *names: str) -> str:
    """First attribute name that exists on the model (spec name first, legacy name second)."""
    for name in names:
        if hasattr(model, name):
            return name
    raise AttributeError(f"{model.__name__} has none of the columns {names}")


STEPS = _field(DailyMetric, "step_count", "steps")
SPLIT = _field(Workout, "split_name", "workout_type")
EXERCISE = _field(WorkoutSet, "exercise_name", "exercise")
HAS_METRIC_NOTES = hasattr(DailyMetric, "notes")
HAS_DURATION = hasattr(Workout, "duration_mins")
HAS_RPE = hasattr(WorkoutSet, "rpe")


# --------------------------------------------------------------------------- serialization
# The API always speaks the spec's field names, whichever models.py version is installed.
def _iso(d: date | None) -> str | None:
    return d.isoformat() if d is not None else None


def _serialize_metric(m: DailyMetric) -> dict[str, Any]:
    return {
        "id": m.id,
        "date": _iso(m.date),
        "body_weight_kg": m.body_weight_kg,
        "step_count": getattr(m, STEPS),
        "notes": getattr(m, "notes", None),
    }


def _serialize_set(s: WorkoutSet) -> dict[str, Any]:
    return {
        "id": s.id,
        "workout_id": s.workout_id,
        "exercise_name": getattr(s, EXERCISE),
        "set_number": s.set_number,
        "weight_kg": s.weight_kg,
        "reps": s.reps,
        "rpe": getattr(s, "rpe", None),
        "calculated_e1rm": s.calculated_e1rm,
    }


def _serialize_workout(w: Workout) -> dict[str, Any]:
    return {
        "id": w.id,
        "date": _iso(w.date),
        "split_name": getattr(w, SPLIT),
        "duration_mins": getattr(w, "duration_mins", None),
        "sets": [_serialize_set(s) for s in sorted(w.sets, key=lambda s: (s.set_number, s.id))],
    }


# --------------------------------------------------------------------------- validation
def _require_json() -> dict[str, Any]:
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ValidationError("Request body must be a JSON object.")
    return payload


def _parse_date(value: Any, field: str = "date") -> date:
    if value in (None, ""):
        raise ValidationError(f"'{field}' is required.")
    if not isinstance(value, str):
        raise ValidationError(f"'{field}' must be an ISO date string (YYYY-MM-DD).")
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ValidationError(f"'{field}' must be an ISO date (YYYY-MM-DD).") from None


def _parse_number(
    value: Any,
    field: str,
    *,
    kind: type[int] | type[float],
    required: bool = False,
    min_value: float | None = None,
    max_value: float | None = None,
    exclusive_min: bool = False,
) -> int | float | None:
    if value is None or value == "":
        if required:
            raise ValidationError(f"'{field}' is required.")
        return None
    if isinstance(value, bool):
        raise ValidationError(f"'{field}' must be a number.")
    try:
        as_float = float(value)
    except (TypeError, ValueError):
        raise ValidationError(f"'{field}' must be a number.") from None
    if not math.isfinite(as_float):
        raise ValidationError(f"'{field}' must be a finite number.")
    if kind is int and not as_float.is_integer():
        raise ValidationError(f"'{field}' must be a whole number.")
    number = int(as_float) if kind is int else as_float

    if min_value is not None and (number <= min_value if exclusive_min else number < min_value):
        op = ">" if exclusive_min else ">="
        raise ValidationError(f"'{field}' must be {op} {min_value}.")
    if max_value is not None and number > max_value:
        raise ValidationError(f"'{field}' must be <= {max_value}.")
    return number


def _parse_text(value: Any, field: str, *, max_len: int, required: bool = False) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ValidationError(f"'{field}' is required.")
        return None
    if not isinstance(value, str):
        raise ValidationError(f"'{field}' must be a string.")
    text = value.strip()
    if len(text) > max_len:
        raise ValidationError(f"'{field}' must be at most {max_len} characters.")
    return text


def _parse_set(raw: Any, index: int) -> dict[str, Any]:
    """Validate one set and return WorkoutSet constructor kwargs (model attribute names)."""
    if not isinstance(raw, dict):
        raise ValidationError(f"sets[{index}] must be an object.")
    p = f"sets[{index}]."

    weight = _parse_number(raw.get("weight_kg"), p + "weight_kg", kind=float, required=True,
                           min_value=0, exclusive_min=True, max_value=1000)
    reps = _parse_number(raw.get("reps"), p + "reps", kind=int, required=True,
                         min_value=1, max_value=100)
    fields: dict[str, Any] = {
        EXERCISE: _parse_text(raw.get("exercise_name"), p + "exercise_name",
                              max_len=100, required=True),
        "set_number": _parse_number(raw.get("set_number"), p + "set_number", kind=int,
                                    required=True, min_value=1),
        "weight_kg": weight,
        "reps": reps,
        # High-rep sets (> 10) are still stored with an e1RM; analytics excludes them from peaks.
        "calculated_e1rm": epley_e1rm(weight, reps),
    }
    rpe = _parse_number(raw.get("rpe"), p + "rpe", kind=float, min_value=1, max_value=10)
    if HAS_RPE:
        fields["rpe"] = rpe
    return fields


# --------------------------------------------------------------------------- routes
@app.get("/")
def index() -> str:
    return render_template("index.html")


@app.get("/api/dashboard")
def dashboard() -> tuple[Any, int]:
    days = _parse_number(request.args.get("days"), "days", kind=int,
                         min_value=1, max_value=MAX_DAYS) or DEFAULT_DAYS
    exercise = (request.args.get("exercise") or "").strip() or DEFAULT_EXERCISE

    exercise_col = getattr(WorkoutSet, EXERCISE)
    exercises = sorted(
        (name for (name,) in db.session.query(exercise_col).distinct()),
        key=str.casefold,
    )
    recent = (
        Workout.query.order_by(Workout.date.desc(), Workout.id.desc())
        .limit(RECENT_WORKOUTS_LIMIT)
        .all()
    )
    return jsonify({
        "daily_trends": get_daily_trends(days),
        "exercise_progression": get_exercise_progression(exercise, days),
        "exercises": exercises,
        "recent_workouts": [_serialize_workout(w) for w in recent],
    }), 200


@app.post("/api/metrics")
def upsert_metric() -> tuple[Any, int]:
    """Insert or partially update the DailyMetric for `date`.

    Only keys present in the body are written, so an explicit null clears a value
    while an omitted key leaves the stored value untouched.
    """
    payload = _require_json()
    day = _parse_date(payload.get("date"))

    updates: dict[str, Any] = {}
    if "body_weight_kg" in payload:
        updates["body_weight_kg"] = _parse_number(
            payload["body_weight_kg"], "body_weight_kg", kind=float,
            min_value=0, exclusive_min=True, max_value=500)
    if "step_count" in payload:
        updates[STEPS] = _parse_number(
            payload["step_count"], "step_count", kind=int, min_value=0, max_value=200_000)
    if "notes" in payload:
        notes = _parse_text(payload["notes"], "notes", max_len=255)
        if HAS_METRIC_NOTES:
            updates["notes"] = notes
    if not {"body_weight_kg", "step_count", "notes"} & payload.keys():
        raise ValidationError("Provide at least one of 'body_weight_kg', 'step_count', 'notes'.")

    metric = DailyMetric.query.filter_by(date=day).one_or_none()
    created = metric is None
    if created:
        metric = DailyMetric(date=day)
        db.session.add(metric)
    for attr, value in updates.items():
        setattr(metric, attr, value)
    db.session.commit()
    return jsonify(_serialize_metric(metric)), 201 if created else 200


@app.post("/api/workouts")
def create_workout() -> tuple[Any, int]:
    payload = _require_json()
    day = _parse_date(payload.get("date"))
    split = _parse_text(payload.get("split_name"), "split_name", max_len=50, required=True)
    duration = _parse_number(payload.get("duration_mins"), "duration_mins", kind=int,
                             min_value=1, max_value=1440)

    raw_sets = payload.get("sets")
    if not isinstance(raw_sets, list) or not raw_sets:
        raise ValidationError("'sets' must be a non-empty list.")
    set_fields = [_parse_set(raw, i) for i, raw in enumerate(raw_sets)]

    seen: set[tuple[str, int]] = set()
    for i, f in enumerate(set_fields):
        key = (f[EXERCISE].casefold(), f["set_number"])
        if key in seen:
            raise ValidationError(
                f"sets[{i}]: duplicate set_number {f['set_number']} for '{f[EXERCISE]}'.")
        seen.add(key)

    workout = Workout(date=day, **{SPLIT: split})
    if HAS_DURATION:
        workout.duration_mins = duration
    workout.sets = [WorkoutSet(**f) for f in set_fields]
    db.session.add(workout)
    db.session.commit()  # workout + all sets commit (or roll back) together
    return jsonify(_serialize_workout(workout)), 201


@app.get("/api/exercises/<path:exercise_name>/last")
def last_exercise_session(exercise_name: str) -> tuple[Any, int]:
    """Sets for `exercise_name` from the most recent workout that included it."""
    column = getattr(WorkoutSet, EXERCISE)
    matches = func.lower(column) == exercise_name.strip().lower()

    workout = (
        Workout.query.join(Workout.sets)
        .filter(matches)
        .order_by(Workout.date.desc(), Workout.id.desc())
        .first()
    )
    if workout is None:
        return jsonify(exercise_name=exercise_name, date=None, sets=[]), 200

    sets = (
        WorkoutSet.query.filter(WorkoutSet.workout_id == workout.id, matches)
        .order_by(WorkoutSet.set_number, WorkoutSet.id)
        .all()
    )
    return jsonify(
        exercise_name=getattr(sets[0], EXERCISE),
        date=_iso(workout.date),
        sets=[
            {
                "set_number": s.set_number,
                "weight_kg": s.weight_kg,
                "reps": s.reps,
                "rpe": getattr(s, "rpe", None),
            }
            for s in sets
        ],
    ), 200


# --------------------------------------------------------------------------- errors
@app.errorhandler(ValidationError)
def handle_validation_error(err: ValidationError) -> tuple[Any, int]:
    return jsonify(error=str(err)), 400


@app.errorhandler(IntegrityError)
def handle_integrity_error(err: IntegrityError) -> tuple[Any, int]:
    db.session.rollback()
    return jsonify(error="Conflicting record; please retry."), 409


@app.errorhandler(SQLAlchemyError)
def handle_db_error(err: SQLAlchemyError) -> tuple[Any, int]:
    db.session.rollback()
    app.logger.exception("Database error")
    return jsonify(error="Database error."), 500


@app.errorhandler(HTTPException)
def handle_http_error(err: HTTPException) -> Any:
    if request.path.startswith("/api/"):
        return jsonify(error=err.description), err.code
    return err


if __name__ == "__main__":
    app.run(debug=True)
