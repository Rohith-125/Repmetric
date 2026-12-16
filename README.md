# RepMetrics — Strength & Body Recomposition Analytics Dashboard

A full-stack personal fitness and strength telemetry web application built with **Python**, **Flask**, **SQLAlchemy**, **SQLite**, **Tailwind CSS**, and **Chart.js**. RepMetrics logs daily body weight, step counts, and resistance training sets to compute estimated 1RM (e1RM) progression curves, 7-day rolling averages, and automated plateau detection alerts.

## Features
- **Estimated 1RM Progression Curves:** Computes session peak e1RM using the Epley formula (capped at $\le 10$ reps to prevent high-rep distortion) and plots session-by-session progression alongside a 3-week rolling average.
- **Automated Plateau Detection:** Flags a plateau warning when an exercise's 3-week rolling average e1RM changes by less than `0.5%` across three consecutive active training weeks—filtering out single bad sessions or missed weeks.
- **Body Weight & Step Smoothing:** Smooths daily scale fluctuations and step counts using 7-day Simple Moving Averages (SMA) over chronological dates while gracefully handling missing check-in days.
- **Quick-Log REST API:** Upserts daily body metrics (`POST /api/metrics`) and records multi-set workouts in single database transactions (`POST /api/workouts`).

## Screenshots
> *Tip: Create an `assets/` folder, save two screenshots of your dashboard (`dashboard-strength.png` and `dashboard-trends.png`), and keep the links below.*

![Strength Progression & Plateau Alert](assets/dashboard-strength.png)
![Body Weight & Step Trends](assets/dashboard-trends.png)

## Tech Stack
- **Backend:** Python 3.10+, Flask, Flask-SQLAlchemy
- **Database:** SQLite
- **Analytics Engine:** Pure Python (`statistics`, `datetime`, `collections`)
- **Frontend:** HTML5, Tailwind CSS, Chart.js

## Project Structure
```text
├── app.py              # Flask routes and REST JSON API endpoints
├── models.py           # SQLAlchemy models (DailyMetric, Workout, WorkoutSet)
├── analytics.py        # Pure-Python e1RM, 7-day SMA, and plateau detection engine
├── seed.py             # Generates 60 days of sample training & metric data
├── requirements.txt    # Python dependencies
└── templates/
    └── index.html      # Single-page dark-mode Chart.js dashboard