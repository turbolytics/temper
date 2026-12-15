#!/bin/sh
# A row's expected results, from plain PostgreSQL 17.12 (the same major and minor as Supabase's image,
# postgres@sha256:87c8b42f...).
#
#   ./record/expected_from_postgres.sh <project>    # writes projects/<project>/expected/*.json
#
# It runs the project's own expected-steps.sh in the runner image, against plain Postgres reached as `pg`.
# Plain Postgres has no pooler, so every connection path connects directly. Each path's expected result
# is what plain Postgres gives.
set -eu
cd "$(dirname "$0")/.."
project=$1
PG=postgres@sha256:87c8b42f423b45d5247e6aa8fdb2e7762fec164c68a50fe3eb07e7bfcaf4dbcf
RUNNER=${RUNNER:-dbt-runner}
net=expected-$project-$$
docker network create "$net" >/dev/null
trap 'docker rm -f "$net-pg" >/dev/null 2>&1; docker network rm "$net" >/dev/null 2>&1' EXIT
docker run -d --name "$net-pg" --network "$net" --network-alias pg -e POSTGRES_PASSWORD=postgres "$PG" >/dev/null
until docker exec "$net-pg" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; do sleep 1; done
docker run --rm --network "$net" -v "$PWD/projects/$project/expected:/expected" -e TEMPER_OBSERVED=/expected \
  -e DATABASE_URL_DIRECT=postgres://postgres:postgres@pg:5432/postgres -e CHECKPOINT_DISABLE=1 -e HOME=/tmp/home \
  -w "/projects/supabase/$project" --entrypoint sh "$RUNNER" "/projects/supabase/$project/expected-steps.sh"
ls "projects/$project/expected"
