"""Seed fitness.db with 60 days of synthetic recomp data ending today.

Run:  python seed.py
"""
import random
from datetime import date, timedelta

from flask import Flask

from models import DailyMetric, Workout, WorkoutSet, db

DAYS = 60
PLATEAU_DAYS = 21          # Deadlift is flat for the final 3 weeks
RNG_SEED = 42              # Same noise pattern on every run

# 6 training days, then 1 rest day (None)
ROTATION = ["Push", "Pull", "Legs", "Push", "Pull", "Legs", None]
MAIN_LIFT = {"Push": "Bench Press", "Pull": "Deadlift", "Legs": "Squat"}
REP_SCHEMES = {"Bench Press": [5, 6, 8], "Squat": [5, 6], "Deadlift": [3, 5]}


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
    """Intended top-set e1RM for a lift on a given day, with session noise."""
    t = day_idx / (DAYS - 1)
    if lift == "Bench Press":
        return lerp(80, 88, t) + random.uniform(-1.0, 1.0)
    if lift == "Squat":
        return lerp(95, 105, t) + random.uniform(-1.5, 1.5)
    if lift == "Deadlift":
        if days_ago < PLATEAU_DAYS:
            return 160 + random.uniform(-1.2, 1.2)          # plateau
        ramp_len = DAYS - PLATEAU_DAYS
        return lerp(148, 160, day_idx / (ramp_len - 1)) + random.uniform(-1.5, 1.5)
    raise ValueError(lift)


def build_sets(lift, day_idx, days_ago):
    """One top set near the target e1RM, then two back-off sets at ~90%."""
    reps = random.choice(REP_SCHEMES[lift])
    top_weight = round_to_plate(target_e1rm(lift, day_idx, days_ago) / (1 + reps / 30))
    sets = [WorkoutSet(exercise=lift, set_number=1, weight_kg=top_weight, reps=reps)]
    backoff = round_to_plate(top_weight * 0.9)
    for n in (2, 3):
        sets.append(WorkoutSet(exercise=lift, set_number=n, weight_kg=backoff,
                               reps=reps + random.choice([1, 2])))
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
        metrics.append(DailyMetric(
            date=day,
            body_weight_kg=round(trend + random.uniform(-0.4, 0.4), 1),
            steps=random.randint(6000, 11000),
        ))

        session = ROTATION[i % len(ROTATION)]
        if session is None:
            continue
        w = Workout(date=day, workout_type=session)
        w.sets = build_sets(MAIN_LIFT[session], i, days_ago)
        workouts.append(w)

    db.drop_all()
    db.create_all()
    db.session.add_all(metrics + workouts)
    db.session.commit()
    return start, today, metrics, workouts


def print_summary(start, today, metrics, workouts):
    n_sets = sum(len(w.sets) for w in workouts)
    print("Seeded fitness.db")
    print(f"  Date range:     {start} -> {today} ({DAYS} days)")
    print(f"  daily_metrics:  {len(metrics)} rows")
    print(f"  workouts:       {len(workouts)} rows")
    print(f"  workout_sets:   {n_sets} rows")
    print(f"  Body weight:    {metrics[0].body_weight_kg} kg -> {metrics[-1].body_weight_kg} kg")

    print("  Top-set e1RM (first -> last):")
    for lift in ("Bench Press", "Squat", "Deadlift"):
        tops = [(w.date, w.sets[0].calculated_e1rm) for w in workouts if w.sets[0].exercise == lift]
        print(f"    {lift:<12} {tops[0][1]:>6.1f} -> {tops[-1][1]:>6.1f} kg  ({len(tops)} sessions)")

    cutoff = today - timedelta(days=PLATEAU_DAYS - 1)
    plateau = [w.sets[0].calculated_e1rm for w in workouts
               if w.sets[0].exercise == "Deadlift" and w.date >= cutoff]
    print(f"  Deadlift last {PLATEAU_DAYS} days: {len(plateau)} sessions, "
          f"e1RM range {min(plateau):.1f}-{max(plateau):.1f} kg (plateau)")


if __name__ == "__main__":
    app = create_app()
    with app.app_context():
        print_summary(*seed())
