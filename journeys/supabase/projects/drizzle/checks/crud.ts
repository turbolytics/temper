// Create, read, update and delete one user through Drizzle and Postgres.js, with the client the guide's
// db.ts builds: postgres(DATABASE_URL, { prepare: false }). The "prepared" path builds it without
// prepare: false, Postgres.js's default. Writes $TEMPER_OBSERVED/crud-<path>.json.
//   node checks/crud.ts <path> [prepared]
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/postgres-js";
import postgres from "postgres";
import { users } from "../schema.ts";

const [path, mode] = process.argv.slice(2);
const client = postgres(process.env.DATABASE_URL!, mode === "prepared" ? {} : { prepare: false });
const db = drizzle(client);
const seen: Record<string, unknown> = {};
const name = `Ada ${path}`;
try {
  const [created] = await db.insert(users).values({ fullName: name, phone: "555-0100" }).returning();
  seen.create = { full_name: created.fullName, phone: created.phone };
  const found = await db.select().from(users).where(eq(users.id, created.id));
  seen.read = found.map((u) => ({ full_name: u.fullName, phone: u.phone }));
  const [updated] = await db.update(users).set({ phone: "555-0199" }).where(eq(users.id, created.id)).returning();
  seen.update = { phone: updated.phone };
  await db.delete(users).where(eq(users.id, created.id));
  // The same statement again: a prepared statement is reused on the second run.
  const again = await db.select().from(users).where(eq(users.id, created.id));
  const twice = await db.select().from(users).where(eq(users.id, created.id));
  seen.after_delete = [again.length, twice.length];
} catch (e) {
  seen.error = e instanceof Error ? e.message.split("\n")[0] : String(e);
} finally {
  await client.end();
}
writeFileSync(join(process.env.TEMPER_OBSERVED!, `crud-${path}.json`), JSON.stringify(seen, null, 1));
