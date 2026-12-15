// Run supabase/<name>.sql as postgres, with {{RUNNER}} replaced by this runner's host name, where the
// stand-ins listen. The database reaches the runner by that name on the cell's network.
//   node checks/setup.mjs stripe|firebase
import { readFileSync } from "node:fs";
import { hostname } from "node:os";
import pg from "pg";

const sql = readFileSync(`supabase/${process.argv[2]}.sql`, "utf8").replaceAll("{{RUNNER}}", hostname());
const client = new pg.Client({ connectionString: process.env.DATABASE_URL_DIRECT });
await client.connect();
try {
  await client.query(sql);
} finally {
  await client.end();
}
