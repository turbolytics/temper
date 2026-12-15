// One part: a Supabase client built as each provider's guide builds it (createClient with accessToken),
// carrying that provider's token shape, then the request the part names. Writes $TEMPER_OBSERVED/<part>.json.
//   node checks/part.mjs <part>
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { createClient } from "@supabase/supabase-js";
import { token } from "../tokens.mjs";

const client = (shape) => createClient(process.env.SUPABASE_URL, process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY,
  { accessToken: async () => token(shape) });
const rows = ({ data, error, status }, field) =>
  error ? { status, error_code: error.code } : { status, rows: data.map((r) => r[field]).sort() };
const write = ({ error, status }) => ({ status, error_code: error ? error.code : null });

const PARTS = {
  "clerk-select-own-organization": () => client("clerk-member").from("secured_table").select("organization_id")
    .then((r) => rows(r, "organization_id")),
  "clerk-admin-insert": () => client("clerk-admin").from("secured_table").insert({ organization_id: "org_alpha" })
    .then(write),
  "clerk-member-insert-refused": () => client("clerk-member").from("secured_table")
    .insert({ organization_id: "org_alpha" }).then(write),
  "clerk-no-second-factor-sees-nothing": () => client("clerk-no-second-factor").from("secured_table")
    .select("organization_id").then((r) => rows(r, "organization_id")),
  "firebase-own-rows": () => client("firebase-first-user").from("firebase_notes").select("body")
    .then((r) => rows(r, "body")),
  "firebase-other-users-rows-hidden": () => client("firebase-second-user").from("firebase_notes").select("body")
    .then((r) => rows(r, "body")),
  "cognito-role-claim-is-authenticated": () => client("cognito-with-role").rpc("whoami")
    .then(({ data, error, status }) => ({ status, role: error ? null : data, error_code: error ? error.code : null })),
  "cognito-no-role-claim-is-anon": () => client("cognito-without-role").rpc("whoami")
    .then(({ data, error, status }) => ({ status, role: error ? null : data, error_code: error ? error.code : null })),
};

const part = process.argv[2];
const seen = await PARTS[part]();
writeFileSync(join(process.env.TEMPER_OBSERVED, `${part}.json`), JSON.stringify(seen, null, 1));
