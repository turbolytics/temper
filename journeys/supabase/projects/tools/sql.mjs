// Run a SQL file as postgres over the direct connection, as the dashboard's SQL editor runs a snippet.
//   node /projects/supabase/tools/sql.mjs <file.sql>
import { readFileSync } from "node:fs";
import pg from "pg";

const client = new pg.Client({ connectionString: process.env.DATABASE_URL_DIRECT });
await client.connect();
try {
  await client.query(readFileSync(process.argv[2], "utf8"));
} finally {
  await client.end();
}
