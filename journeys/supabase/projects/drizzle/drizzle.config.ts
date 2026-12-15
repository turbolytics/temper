// drizzle-kit's configuration for PostgreSQL, from Drizzle's "Get started with PostgreSQL" docs
// (https://orm.drizzle.team/docs/get-started/postgresql-new, read 2026-12-14), with the schema path the
// Supabase guide uses. The runner sets DATABASE_URL, so the docs' `import 'dotenv/config'` is left out.
import { defineConfig } from 'drizzle-kit';

export default defineConfig({
  out: './drizzle',
  schema: './schema.ts',
  dialect: 'postgresql',
  dbCredentials: {
    url: process.env.DATABASE_URL!,
  },
});
