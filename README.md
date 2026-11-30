# Multi-Platform Flight Telemetry and Data Analysis System

*Çoklu Platform Uçuş Telemetri ve Veri Analiz Sistemi* — Software Engineering term project
(Sivas University of Science and Technology, Computer Engineering).

A web application that collects, stores, visualises and analyses flight telemetry from
multiple platforms (fixed-wing, helicopter, multirotor, VTOL…). Telemetry files (CSV or
PX4 ULog) are imported into a common relational structure, charted, checked against
data-quality rules and configurable thresholds, and summarised in downloadable PDF reports.

## Features (mapped to the proposal)

| Proposal module | Implementation |
|---|---|
| 6.1 User and access management | Registration, login/logout, profile, password change. Roles: **Administrator**, **Analyst** (read/write), **Viewer** (read-only). Each user sees only their own platforms/flights. |
| 6.2 Platform and flight management | CRUD for platforms, sensors and flights; flight list with platform/status/date/text filters and pagination. |
| 6.3 Telemetry import and validation | CSV (wide format, auto-detects delimiter, BOM, ISO / relative / epoch timestamps) and **PX4 ULog (.ulg)** import. Validates columns, timestamps, numeric values; logs rejected rows, missing values and duplicate timestamps. Optional down-sampling. |
| 6.4 Dashboard and visualisation | Dashboard with KPI tiles and charts; per-flight multi-sensor time-series chart (Chart.js) with time-range selection and dual y-axes; cross-flight comparison chart on a common time base. |
| 6.5 Analysis and alerts | Min/max/mean/std/first/last per sensor; alerts for threshold rules, time gaps, constant signals, statistical outliers, missing data and duplicate timestamps. Alerts can be acknowledged. |
| 6.6 Report generation | Flight summary report (platform details, timing, statistics, alerts) stored as JSON and downloadable as **PDF** (ReportLab) or JSON. Telemetry export as CSV. |

## Technology stack

Python 3.12+ · Django 5/6 · PostgreSQL (SQLite for local dev) · Bootstrap 5 · Chart.js 4 ·
ReportLab · pyulog · Gunicorn + WhiteNoise.

## Database (9 tables)

`users`, `platforms`, `sensors`, `flights`, `telemetry_records`, `telemetry_imports`,
`threshold_rules`, `alerts`, `analysis_reports` — see `telemetry/models.py` for fields and
foreign keys. The schema is created with `python manage.py migrate`.

## Local setup

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                   # edit if needed
python manage.py migrate
python manage.py seed_demo                             # optional demo data (demo / demo12345)
python manage.py runserver
```

Open http://127.0.0.1:8000. Create a superuser for `/admin/` with `python manage.py createsuperuser`.

Run the tests with `python manage.py test`.

### Using PostgreSQL locally

Set `DATABASE_URL=postgres://USER:PASSWORD@localhost:5432/flight_telemetry` in `.env`, or run
`docker compose up --build` which starts PostgreSQL 16 and the app together.

## Importing PX4 data

1. Open a log on https://review.px4.io (or any public PX4 log) and click **Download Log File**
   to get a `.ulg` file. Create a flight, choose the file in the *Import telemetry* panel and
   click *Import*. Topics `vehicle_gps_position`, `vehicle_local_position`,
   `vehicle_global_position`, `vehicle_air_data`, `battery_status`, `airspeed`,
   `vehicle_attitude` (converted to roll/pitch/yaw) and `cpuload` are mapped to sensors.
   Timestamps are anchored to the GPS UTC time when the log contains it.
2. Alternatively convert a log with `ulog2csv flight.ulg` (installed with pyulog) and import
   one of the generated CSV files (e.g. `flight_vehicle_gps_position_0.csv`); the
   `timestamp` column is interpreted as microseconds since boot relative to the flight start.
   **Real logs included:** `sample_data/real_px4/` contains three real PX4 v1.17 logs
   (MicoAir H743 V2 quadcopter, 1.5–3.5 min, downloaded from Flight Review). `seed_demo` imports them
   automatically. They contain battery, attitude, barometer, local-position and CPU topics but
   **no GPS**, so the GPS/airspeed mappings are implemented but not yet verified against real data,
   and the local-position channels drift (no GPS fix).
3. Any other CSV works as long as the first (or a recognisably named) column is a timestamp and
   the rest are numeric: see `sample_data/` for examples.

## Deployment

The app is 12-factor: configuration via environment variables, static files served by
WhiteNoise, PostgreSQL via `DATABASE_URL`.

**Render (free tier, recommended)** — push to GitHub, then *New → Blueprint* and pick the repo;
`render.yaml` provisions a PostgreSQL database and the web service. The admin account and the demo data
are created during the build from the `DJANGO_SUPERUSER_*` and `SEED_DEMO` variables, because free plans
have no shell access. A step-by-step guide (in Turkish) is in `DEPLOY_TR.md`.

**Railway / Heroku-style hosts** — use the `Procfile`; set `SECRET_KEY`, `DEBUG=False`,
`ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` and `DATABASE_URL`.

**Docker** — `docker build -t flight-telemetry .` and run with the same environment variables.

Production checklist: `DEBUG=False`, a long random `SECRET_KEY`, `ALLOWED_HOSTS` set to your
domain, `CSRF_TRUSTED_ORIGINS=https://your-domain`. Generated PDF files are stored under
`media/`; on hosts with ephemeral disks the PDF is regenerated from the stored JSON summary on
download, so nothing is lost.

## Project layout

```
config/                 Django settings, URLs, WSGI
telemetry/
  models.py             9 relational tables
  forms.py, views.py, urls.py, admin.py
  services/importers.py CSV and PX4 ULog importers + validation
  services/analysis.py  statistics, chart series, alert detection
  services/reports.py   JSON summary + PDF rendering
  management/commands/seed_demo.py
  sample_data.py        synthetic flight generator (demo + tests)
  tests.py              unit and integration tests
templates/, static/     Bootstrap UI, Chart.js (vendored, no CDN needed)
sample_data/            example CSV files to try the import
```
