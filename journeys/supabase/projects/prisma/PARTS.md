# Prisma: parts

The project is what Supabase's Prisma guide builds (supabase/supabase
`apps/docs/content/guides/database/prisma.mdx` @3abaa60, read 2026-12-14): the
packages its install commands resolve (`package-lock.json`), the
`prisma.config.ts` and `prisma/schema.prisma` that `npx prisma init` writes,
with the guide's two models, and the guide's `index.ts`. Expected results come
from `record/expected_from_postgres.sh`: the same steps on plain PostgreSQL 17.12.

| Part | Step | Connection | Source |
|---|---|---|---|
| `prisma-user` | `supabase/prisma-user.sql` as postgres | direct | [Step 1](https://supabase.com/docs/guides/database/prisma#create-a-custom-user-for-prisma) |
| `migrate` | `npx prisma migrate dev --name first_prisma_migration` | session pooler | [Step 5](https://supabase.com/docs/guides/database/prisma#migrate-and-generate-your-prisma-client) |
| `generate` | `npx prisma generate` | none | [Step 5](https://supabase.com/docs/guides/database/prisma#migrate-and-generate-your-prisma-client) |
| `test-api` | `npx tsx index.ts` | session pooler | [Step 6](https://supabase.com/docs/guides/database/prisma#test-your-api) |
| `crud-session` | create, read, update, delete one user | session pooler, port 5432 | [Step 3](https://supabase.com/docs/guides/database/prisma#add-your-connection-information-to-your-env-file) |
| `crud-direct` | the same | direct connection | [Step 3](https://supabase.com/docs/guides/database/prisma#add-your-connection-information-to-your-env-file) |
| `crud-transaction` | the same | transaction pooler, port 6543, `pgbouncer=true` | [Step 3](https://supabase.com/docs/guides/database/prisma#add-your-connection-information-to-your-env-file) |
| `crud-transaction-no-pgbouncer-flag` | the same | transaction pooler, port 6543, no flag | [Step 3](https://supabase.com/docs/guides/database/prisma#add-your-connection-information-to-your-env-file) |
