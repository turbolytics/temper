# Supabase partner matrix: the other five rows

Status: approved in conversation (2026-12-14), as an addendum to
`2026-12-14-supabase-partner-matrix-design.md`. Everything there still holds:
offline, public, mechanical results, each part citing the doc it follows.

## Rows, in build order

1. **Drizzle.** Supabase's Drizzle guide: `drizzle-orm` with Postgres.js
   through the transaction pooler and `prepare: false`, the guide's `db.ts`
   as written. Parts: `drizzle-kit push`, then create, read, update and delete
   over the transaction pooler (with and without `prepare: false`), the
   session pooler and the direct connection. Expected results come from the
   same steps on plain PostgreSQL 17.12, as Prisma's do.
2. **Supabase Wrappers.** Stripe, Firebase and BigQuery, each created as
   Supabase's wrapper docs show, against the stand-ins Supabase's own wrapper
   CI runs (`supabase/wrappers` `.ci/docker-compose-native.yaml`):
   `stripe-mock` 0.188.0, the Firebase emulator, and the BigQuery emulator.
   Firebase uses `access_token 'owner'` and BigQuery `mock_auth 'true'`, the
   options Supabase's own tests use. A part holds when the foreign table's rows
   equal what the stand-in returns, or holds, directly.
3. **pgvector with an AI SDK.** Supabase's own embeddings guide, with a small
   embedding model baked into the image. Parts: the extension, the table, storing
   embeddings, a similarity query's order.
4. **Django and SQLAlchemy through the pooler.** Supabase has no guide for
   either, so each follows its own documentation for transaction poolers
   (Django's server-side cursor setting, psycopg's prepared statements,
   SQLAlchemy's pool) and Supabase's pooler docs. Parts: migrate or create,
   then create, read, update and delete over each connection path, with and
   without the documented pooler settings.
5. **Windmill.** Self-hosted Windmill runs a job that writes to Supabase. If
   Windmill can't run a job offline, the row is left out and the page says
   nothing about it.

## Decided here

- **Stand-ins run in the runner, not as Supabase companions.** Only the wrappers
  row pays their start time. A row's own step starts each stand-in. Postgres
  reaches the runner by its container name.
- **Services get their recorded network aliases.** The CLI's network gives
  `db`, `kong` and others. The Drizzle guide's `db.ts` rewrites a local
  `supabase_db_*` host to `db`, so without the aliases a cell would fail where
  `supabase start` doesn't. The platform passes every recorded alias.
- **Python steps.** The `app` runner also runs `python` steps, for Django and
  SQLAlchemy, from a Python environment in the runner image.

## Anti-goals

Same as the first design. Also: no stand-in we wrote ourselves when the
partner or Supabase ships one, and no row that needs the internet.
