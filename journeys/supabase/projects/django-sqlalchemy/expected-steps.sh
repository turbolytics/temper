#!/bin/sh
# Django's and SQLAlchemy's expected results on plain Postgres (record/expected_from_postgres.sh runs this).
set -e
export PATH=/projects/supabase/django-sqlalchemy/.venv/bin:$PATH DATABASE_URL=postgres://postgres:postgres@pg:5432/postgres
python manage.py migrate --noinput
for p in direct session transaction transaction-defaults; do python checks/django_crud.py "$p"; done
python checks/sqlalchemy_crud.py create direct
for p in direct session transaction transaction-defaults; do python checks/sqlalchemy_crud.py crud "$p"; done
