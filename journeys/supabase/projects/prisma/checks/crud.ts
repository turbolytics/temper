// Create, read, update and delete one user through the Prisma client, built as the guide's index.ts
// builds it, over DATABASE_URL. Writes what it saw to $TEMPER_OBSERVED/crud-<path>.json.
//   npx tsx checks/crud.ts <path>
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { PrismaClient } from "../generated/prisma/client";
import { PrismaPg } from "@prisma/adapter-pg";

const path = process.argv[2];
const adapter = new PrismaPg({ connectionString: process.env.DATABASE_URL });
const prisma = new PrismaClient({ adapter });
const email = `${path}@example.com`;
const seen: Record<string, unknown> = {};
try {
  const created = await prisma.user.create({ data: { email, name: "Ada" } });
  seen.create = { email: created.email, name: created.name };
  const found = await prisma.user.findUnique({ where: { email } });
  seen.read = found && { email: found.email, name: found.name };
  const updated = await prisma.user.update({ where: { email }, data: { name: "Grace" } });
  seen.update = { name: updated.name };
  await prisma.user.delete({ where: { email } });
  seen.after_delete = await prisma.user.count({ where: { email } });
} catch (e) {
  seen.error = e instanceof Error ? e.message.split("\n").filter(Boolean).slice(-1)[0] : String(e);
} finally {
  await prisma.$disconnect();
}
writeFileSync(join(process.env.TEMPER_OBSERVED!, `crud-${path}.json`), JSON.stringify(seen, null, 1));
