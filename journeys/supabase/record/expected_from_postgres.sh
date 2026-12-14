#!/bin/sh
# The Prisma row's expected results, from plain PostgreSQL 17.12 (the same major and minor as
# Supabase's image, postgres@sha256:87c8b42f...).
#
#   ./record/expected_from_postgres.sh      # writes projects/prisma/expected/crud-<path>.json
#
# It runs the row's own steps in the runner image: the guide's prisma user, migrate dev, generate,
# then checks/crud.ts once per connection path. Plain Postgres has no pooler, so every path connects
# directly. Each path's expected result is what plain Postgres gives.
set -eu
cd "$(dirname "$0")/.."
PG=postgres@sha256:87c8b42f423b45d5247e6aa8fdb2e7762fec164c68a50fe3eb07e7bfcaf4dbcf
RUNNER=${RUNNER:-dbt-runner}
net=prisma-expected-$$
docker network create "$net" >/dev/null
trap 'docker rm -f "$net-pg" >/dev/null 2>&1; docker network rm "$net" >/dev/null 2>&1' EXIT
docker run -d --name "$net-pg" --network "$net" --network-alias pg -e POSTGRES_PASSWORD=postgres "$PG" >/dev/null
until docker exec "$net-pg" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; do sleep 1; done
docker run --rm --network "$net" -v "$PWD/projects/prisma/expected:/expected" -e TEMPER_OBSERVED=/expected \
  -e DATABASE_URL_DIRECT=postgres://postgres:postgres@pg:5432/postgres -e CHECKPOINT_DISABLE=1 -e HOME=/tmp/home \
  --entrypoint sh "$RUNNER" -c '
    set -e
    cd /projects/supabase/prisma
    node /projects/supabase/tools/sql.mjs supabase/prisma-user.sql
    export DATABASE_URL=postgres://prisma:custom_password@pg:5432/postgres
    npx prisma migrate dev --name first_prisma_migration
    npx prisma generate
    for p in session direct transaction transaction-no-pgbouncer-flag; do npx tsx checks/crud.ts "$p"; done'
ls projects/prisma/expected
