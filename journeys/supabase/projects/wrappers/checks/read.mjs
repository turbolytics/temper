// Read one foreign table through its wrapper, as postgres, and write the rows: $TEMPER_OBSERVED/<part>.json.
// `direct` reads the same data from the stand-in's own API instead, in the same shape: that is how the
// expected results were written (record the stand-ins' answers once, compare the wrapper with them).
//   node checks/read.mjs <part> [direct]
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import pg from "pg";

const bearer = (token) => ({ headers: { Authorization: `Bearer ${token}` } });
const get = async (url, opts) => {
  const r = await fetch(url, opts);
  if (!r.ok) throw new Error(`${url}: ${r.status} ${await r.text()}`);
  return r.json();
};
const byKey = (k) => (a, b) => String(a[k]).localeCompare(String(b[k]));

const PARTS = {
  "stripe-customers": {
    sql: "select id, email, name from stripe.customers",
    direct: async () => (await get("http://127.0.0.1:12111/v1/customers", bearer("sk_test_123"))).data
      .map((c) => ({ id: c.id, email: c.email, name: c.name })),
    key: "id",
  },
  "stripe-products": {
    sql: "select id, name, active from stripe.products",
    direct: async () => (await get("http://127.0.0.1:12111/v1/products", bearer("sk_test_123"))).data
      .map((p) => ({ id: p.id, name: p.name, active: p.active })),
    key: "id",
  },
  "firebase-users": {
    sql: "select email from firebase.users",
    direct: async () => (await get("http://127.0.0.1:9099/identitytoolkit.googleapis.com/v1/projects/supa/accounts:batchGet",
      bearer("owner"))).users.map((u) => ({ email: u.email })),
    key: "email",
  },
  "firebase-docs": {
    sql: "select name, attrs->'fields'->'name'->>'stringValue' as profile_name from firebase.docs",
    direct: async () => (await get("http://127.0.0.1:8080/v1/projects/supa/databases/(default)/documents/user-profiles",
      bearer("owner"))).documents.map((d) => ({ name: d.name, profile_name: d.fields.name.stringValue })),
    key: "name",
  },
};

const [part, mode] = process.argv.slice(2);
const spec = PARTS[part];
let seen;
if (mode === "direct") {
  seen = { rows: (await spec.direct()).sort(byKey(spec.key)) };
} else {
  const client = new pg.Client({ connectionString: process.env.DATABASE_URL_DIRECT });
  await client.connect();
  try {
    seen = { rows: (await client.query(spec.sql)).rows.sort(byKey(spec.key)) };
  } catch (e) {
    seen = { error: e.message };
  } finally {
    await client.end();
  }
}
writeFileSync(join(process.env.TEMPER_OBSERVED, `${part}.json`), JSON.stringify(seen, null, 1));
