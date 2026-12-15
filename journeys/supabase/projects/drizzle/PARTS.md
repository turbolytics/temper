# Drizzle: parts

The project is what Supabase's Drizzle guide builds (supabase/supabase
`apps/docs/content/guides/database/drizzle.mdx` @ac87f00, read 2026-12-14): the
packages its install commands resolve (`npm i drizzle-orm postgres`,
`npm i -D drizzle-kit`), and its `schema.ts` and `db.ts` as written.
`drizzle.config.ts` follows Drizzle's PostgreSQL docs. Expected results come
from `record/expected_from_postgres.sh drizzle`: the same steps on plain
PostgreSQL 17.12.

| Part | Step | Connection | Source |
|---|---|---|---|
| `db-ts` | `node db.ts`, the guide's file as written | transaction pooler | [Supabase's Drizzle guide](https://supabase.com/docs/guides/database/drizzle) |
| `drizzle-kit-push` | `npx drizzle-kit push` | transaction pooler | [Drizzle's PostgreSQL docs](https://orm.drizzle.team/docs/get-started/postgresql-new) |
| `crud-transaction` | create, read, update, delete one user, `prepare: false` | transaction pooler, port 6543 | [Supabase's Drizzle guide](https://supabase.com/docs/guides/database/drizzle) |
| `crud-transaction-prepared` | the same, without `prepare: false` | transaction pooler, port 6543 | [Supabase's Drizzle guide](https://supabase.com/docs/guides/database/drizzle) |
| `crud-session` | the same, `prepare: false` | session pooler, port 5432 | [Supabase's Drizzle guide](https://supabase.com/docs/guides/database/drizzle) |
| `crud-direct` | the same, `prepare: false` | direct connection | [Supabase's Drizzle guide](https://supabase.com/docs/guides/database/drizzle) |

Each check runs one query twice after the delete, so a prepared statement is
reused.
