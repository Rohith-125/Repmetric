"""Seed fitness.db with 60 days of synthetic recomp data ending today.

Run:  python seed.py
"""
import random
from datetime import date, timedelta

from flask import Flask

from models import DailyMetric, Workout, WorkoutSet, db, epley_e1rm

DAYS = 60
PLATEAU_DAYS = 35          # Deadlift is flat for the final 5 weeks
RNG_SEED = 42              # Same noise pattern on every run

# 6 training days, then 1 rest day (None)
ROTATION = ["Push", "Pull", "Legs", "Push", "Pull", "Legs", None]
PROGRAM = {
    "Push": ["Bench Press", "Incline Dumbbell Press", "Overhead Press"],
    "Pull": ["Deadlift", "Barbell Row", "Lat Pulldown"],
    "Legs": ["Squat", "Romanian Deadlift", "Leg Press"],
}
# exercise: (start e1RM, end e1RM, session noise, rep choices, weight increment)
LIFTS = {
    "Bench Press": (80, 90, 0.8, [5, 6, 8], 1.25),
    "Incline Dumbbell Press": (34, 39, 0.5, [8, 9], 1.25),   # per dumbbell
    "Overhead Press": (50, 56, 0.6, [6, 8], 1.25),
    "Deadlift": (148, 160, 0.5, [3, 5], 1.25),
    "Barbell Row": (85, 95, 1.0, [6, 8], 1.25),
    "Lat Pulldown": (75, 85, 1.0, [8, 10], 2.5),
    "Squat": (95, 106, 0.8, [5, 6], 1.25),
    "Romanian Deadlift": (120, 135, 1.5, [6, 8], 2.5),
    "Leg Press": (220, 255, 3.0, [8, 10], 5.0),
}


def _field(model, *names):
    """First attribute name the model has (spec name first, legacy name second)."""
    return next(n for n in names if hasattr(model, n))


STEPS = _field(DailyMetric, "step_count", "steps")
SPLIT = _field(Workout, "split_name", "workout_type")
EXERCISE = _field(WorkoutSet, "exercise_name", "exercise")
HAS_RPE = hasattr(WorkoutSet, "rpe")


def create_app():
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///fitness.db"
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    db.init_app(app)
    return app


def lerp(a, b, t):
    return a + (b - a) * t


def round_to_plate(kg, step=1.25):
    return round(kg / step) * step


def target_e1rm(lift, day_idx, days_ago):
    """Intended top-set e1RM for a lift on a given day."""
    first, last, noise, _, _ = LIFTS[lift]
    if lift == "Deadlift":
        if days_ago < PLATEAU_DAYS:
            return last                      # no noise, so the plateau is reliable
        t = day_idx / (DAYS - 1 - PLATEAU_DAYS)
    else:
        t = day_idx / (DAYS - 1)
    return lerp(first, last, t) + random.uniform(-noise, noise)


def build_sets(lift, day_idx, days_ago):
    """One top set near the target e1RM, then two back-off sets at ~90%."""
    *_, rep_choices, step = LIFTS[lift]
    reps = random.choice(rep_choices)
    top = round_to_plate(target_e1rm(lift, day_idx, days_ago) / (1 + reps / 30), step)
    backoff = round_to_plate(top * 0.9, step)

    sets = []
    for n in (1, 2, 3):
        weight = top if n == 1 else backoff
        set_reps = reps if n == 1 else reps + random.choice([1, 2])
        fields = {
            EXERCISE: lift,
            "set_number": n,
            "weight_kg": weight,
            "reps": set_reps,
            "calculated_e1rm": epley_e1rm(weight, set_reps),
        }
        rpe = random.choice([8.0, 8.5, 9.0] if n == 1 else [7.0, 7.5, 8.0])
        if HAS_RPE:
            fields["rpe"] = rpe
        sets.append(WorkoutSet(**fields))
    return sets


def seed():
    random.seed(RNG_SEED)
    today = date.today()
    start = today - timedelta(days=DAYS - 1)

    metrics, workouts = [], []
    for i in range(DAYS):
        day = start + timedelta(days=i)
        days_ago = DAYS - 1 - i

        trend = lerp(76.5, 73.5, i / (DAYS - 1))
        metrics.append(DailyMetric(**{
            "date": day,
            "body_weight_kg": round(trend + random.uniform(-0.4, 0.4), 1),
            STEPS: random.randint(6000, 11000),
        }))

        split = ROTATION[i % len(ROTATION)]
        if split is None:
            continue
        w = Workout(**{"date": day, SPLIT: split})
        w.sets = [s for lift in PROGRAM[split] for s in build_sets(lift, i, days_ago)]
        workouts.append(w)

    db.drop_all()
    db.create_all()
    db.session.add_all(metrics + workouts)
    db.session.commit()
    return start, today, metrics, workouts


def print_summary(start, today, metrics, workouts):
    print("Seeded fitness.db")
    print(f"  Date range:     {start} -> {today} ({DAYS} days)")
    print(f"  daily_metrics:  {len(metrics)} rows")
    print(f"  workouts:       {len(workouts)} rows")
    print(f"  workout_sets:   {sum(len(w.sets) for w in workouts)} rows")
    print(f"  Body weight:    {metrics[0].body_weight_kg} kg -> {metrics[-1].body_weight_kg} kg")

    print("  Top-set e1RM (first -> last):")
    for lift in LIFTS:
        tops = [s.calculated_e1rm for w in workouts for s in w.sets
                if getattr(s, EXERCISE) == lift and s.set_number == 1]
        print(f"    {lift:<24} {tops[0]:>6.1f} -> {tops[-1]:>6.1f} kg  ({len(tops)} sessions)")


if __name__ == "__main__":
    app = create_app()
    with app.app_context():
        print_summary(*seed())
