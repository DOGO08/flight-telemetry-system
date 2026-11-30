#!/usr/bin/env bash
# Build script used by Render (and usable on any host): installs deps, collects static files, migrates.
# Optional, controlled by environment variables (useful on plans without shell access):
#   DJANGO_SUPERUSER_USERNAME / _EMAIL / _PASSWORD  -> creates the admin account if missing
#   SEED_DEMO=1                                     -> loads demo + real PX4 data if the demo user has none
set -o errexit
pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input

if [[ -n "${DJANGO_SUPERUSER_USERNAME:-}" && -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]]; then
  python manage.py createsuperuser --noinput --email "${DJANGO_SUPERUSER_EMAIL:-admin@example.com}" \
    || echo "Superuser already exists, skipping."
fi

if [[ "${SEED_DEMO:-0}" == "1" ]]; then
  python manage.py seed_demo || echo "Demo seeding skipped."
fi
