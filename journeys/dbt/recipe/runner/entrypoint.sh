#!/bin/sh
# Build a profiles.yml for the chosen subject host/db, then run the dbt command
# passed as arguments. DBT_TARGET_HOST and DBT_TARGET_DB select the subject and
# the fresh database the oracle created for this run.
set -e
: "${DBT_TARGET_HOST:=postgres_local}"
: "${DBT_TARGET_DB:=postgres}"

cat > /runner/profiles.yml <<EOF
default:
  target: subject
  outputs:
    subject:
      type: postgres
      host: ${DBT_TARGET_HOST}
      port: ${DBT_TARGET_PORT:-5432}
      user: postgres
      password: postgres
      dbname: ${DBT_TARGET_DB}
      schema: public
      threads: ${DBT_THREADS:-4}
EOF

exec "$@"
