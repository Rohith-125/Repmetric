"""SQLAlchemy models for recomp-telemetry."""
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def epley_e1rm(weight_kg, reps):
    """Estimated 1RM via Epley: weight * (1 + reps / 30).

    A single rep is already a true 1RM, so it is returned as-is rather than
    inflated by 3.3%. Returns None for missing or invalid input.
    """
    if weight_kg is None or reps is None or reps < 1 or weight_kg <= 0:
        return None
    if reps == 1:
        return round(float(weight_kg), 2)
    return round(weight_kg * (1 + reps / 30.0), 2)


def _iso(d):
    """Serialize a date to YYYY-MM-DD (or None)."""
    return d.isoformat() if d is not None else None


class DailyMetric(db.Model):
    __tablename__ = "daily_metrics"

    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, nullable=False, unique=True, index=True)
    body_weight_kg = db.Column(db.Float)
    steps = db.Column(db.Integer)

    def to_dict(self):
        return {
            "id": self.id,
            "date": _iso(self.date),
            "body_weight_kg": self.body_weight_kg,
            "steps": self.steps,
        }

    def __repr__(self):
        return f"<DailyMetric {self.date} {self.body_weight_kg}kg {self.steps} steps>"


class Workout(db.Model):
    __tablename__ = "workouts"

    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, nullable=False, index=True)
    workout_type = db.Column(db.String(16), nullable=False)  # Push / Pull / Legs
    notes = db.Column(db.Text)

    sets = db.relationship(
        "WorkoutSet",
        back_populates="workout",
        cascade="all, delete-orphan",
        order_by="WorkoutSet.set_number",
        lazy="selectin",
    )

    def to_dict(self, include_sets=True):
        data = {
            "id": self.id,
            "date": _iso(self.date),
            "workout_type": self.workout_type,
            "notes": self.notes,
        }
        if include_sets:
            data["sets"] = [s.to_dict() for s in self.sets]
        return data

    def __repr__(self):
        return f"<Workout {self.date} {self.workout_type}>"


class WorkoutSet(db.Model):
    __tablename__ = "workout_sets"

    id = db.Column(db.Integer, primary_key=True)
    workout_id = db.Column(db.Integer, db.ForeignKey("workouts.id"), nullable=False, index=True)
    exercise = db.Column(db.String(64), nullable=False, index=True)
    set_number = db.Column(db.Integer, nullable=False)
    weight_kg = db.Column(db.Float, nullable=False)
    reps = db.Column(db.Integer, nullable=False)
    calculated_e1rm = db.Column(db.Float)

    workout = db.relationship("Workout", back_populates="sets")

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        e1rm = epley_e1rm(self.weight_kg, self.reps)
        if e1rm is not None:
            self.calculated_e1rm = e1rm

    def to_dict(self):
        return {
            "id": self.id,
            "workout_id": self.workout_id,
            "date": _iso(self.workout.date) if self.workout else None,
            "exercise": self.exercise,
            "set_number": self.set_number,
            "weight_kg": self.weight_kg,
            "reps": self.reps,
            "calculated_e1rm": self.calculated_e1rm,
        }

    def __repr__(self):
        return f"<WorkoutSet {self.exercise} {self.weight_kg}x{self.reps} e1RM={self.calculated_e1rm}>"
