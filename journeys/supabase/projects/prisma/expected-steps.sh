#!/bin/sh
# Prisma's expected results on plain Postgres (record/expected_from_postgres.sh runs this in the runner).
set -e
node /projects/supabase/tools/sql.mjs supabase/prisma-user.sql
export DATABASE_URL=postgres://prisma:custom_password@pg:5432/postgres
npx prisma migrate dev --name first_prisma_migration
npx prisma generate
for p in session direct transaction transaction-no-pgbouncer-flag; do npx tsx checks/crud.ts "$p"; done
