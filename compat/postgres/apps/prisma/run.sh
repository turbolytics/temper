#!/bin/sh
# Prisma's own PostgreSQL tests, at a pinned release:
#   - the client's functional tests, run the way Prisma's CI runs them for
#     PostgreSQL: Prisma 7's default query path (the client runtime with the
#     query compiler, no Rust query engine) through the node-postgres driver
#     adapter (@prisma/adapter-pg, --adapter js_pg), one test at a time;
#   - the migrate and introspection tests (migrate dev, deploy, diff, reset,
#     status, db push, db pull, db execute), filtered to PostgreSQL.
# Left out: the other providers and adapters (Neon, CockroachDB), Accelerate
# and the remote executor, the edge and wasm runtimes, and the type checks,
# because they don't change the SQL PostgreSQL sees.
set -e
VERSION=7.10.1
psql -q -v ON_ERROR_STOP=1 \
  -c "CREATE ROLE prisma LOGIN SUPERUSER PASSWORD 'prisma'" \
  -c "CREATE DATABASE tests OWNER prisma" \
  -c 'CREATE DATABASE "tests-migrate" OWNER prisma' \
  -c 'CREATE DATABASE "tests-migrate-shadowdb" OWNER prisma' >&2
git clone -q --depth 1 -b "$VERSION" https://github.com/prisma/prisma /work/prisma
cd /work/prisma
export CI=true PRISMA_HIDE_UPDATE_MESSAGE=1
pnpm install --frozen-lockfile > /tmp/install.log 2>&1
pnpm -r run dev > /tmp/build.log 2>&1
# The tests read .db.env, which doesn't override variables already set.
export TEST_POSTGRES_URI="postgres://prisma:prisma@$PGHOST:5432/tests"
export TEST_POSTGRES_URI_MIGRATE="postgres://prisma:prisma@$PGHOST:5432/tests-migrate"
export TEST_POSTGRES_SHADOWDB_URI_MIGRATE="postgres://prisma:prisma@$PGHOST:5432/tests-migrate-shadowdb"
# The functional tests create one database per suite, named in place of PRISMA_DB_NAME.
export TEST_FUNCTIONAL_POSTGRES_URI="postgres://prisma:prisma@$PGHOST:5432/PRISMA_DB_NAME"
export TEST_FUNCTIONAL_POSTGRES_16_URI="$TEST_FUNCTIONAL_POSTGRES_URI"
cd packages/client
# One process runs every suite: give it room (Node's default heap aborts it).
export NODE_OPTIONS=--max-old-space-size=6144
pnpm run test:functional:code --adapter js_pg --generator-type prisma-client-ts --client-runtime client --runInBand \
  > /tmp/functional.log 2>&1 || true
cd ../migrate
pnpm run test -- -t 'postgres' > /tmp/migrate.log 2>&1 || true
# The test summaries, for the parity notes.
for f in functional migrate; do
  echo "== $f" >&2
  grep -h -E "Tests:|Test Suites:|FATAL|heap|Aborted" /tmp/$f.log | head -8 >&2 || true
done
echo "prisma $VERSION"
