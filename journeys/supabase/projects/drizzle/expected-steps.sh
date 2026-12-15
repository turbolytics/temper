#!/bin/sh
# Drizzle's expected results on plain Postgres (record/expected_from_postgres.sh runs this in the runner).
set -e
export DATABASE_URL=postgres://postgres:postgres@pg:5432/postgres
npx drizzle-kit push
node checks/crud.ts transaction
node checks/crud.ts transaction-prepared prepared
node checks/crud.ts session
node checks/crud.ts direct
