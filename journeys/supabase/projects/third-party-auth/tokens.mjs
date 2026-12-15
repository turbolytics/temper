// Tokens shaped like each provider's, signed RS256 with our test key (kid temper-test). Offline: no
// provider is involved. Each shape follows the provider's documented claims, plus the role claim its
// Supabase guide says to add. See PARTS.md for each source.
import { createPrivateKey, sign } from "node:crypto";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const jwk = JSON.parse(readFileSync(fileURLToPath(new URL("./test-key.jwk.json", import.meta.url)), "utf8"));
const key = createPrivateKey({ key: jwk, format: "jwk" });
const b64 = (v) => Buffer.from(typeof v === "string" ? v : JSON.stringify(v)).toString("base64url");

const now = Math.floor(Date.now() / 1000);
const timing = { iat: now, nbf: now, exp: now + 3600 };

const clerk = (sub, org, rol, fva) => ({
  ...timing, azp: "http://localhost:3000", fva, iss: "https://temper-test.clerk.accounts.dev",
  o: { id: org, rol, slg: org.replace("org_", "") }, sid: "sess_2temperTestSession", sub, v: 2,
  role: "authenticated",
});
const firebase = (uid) => ({
  ...timing, iss: "https://securetoken.google.com/temper-test", aud: "temper-test", auth_time: now,
  user_id: uid, sub: uid, email: `${uid.toLowerCase()}@example.com`, email_verified: true,
  firebase: { identities: { email: [`${uid.toLowerCase()}@example.com`] }, sign_in_provider: "password" },
  role: "authenticated",
});
const cognito = (role) => ({
  ...timing, sub: "6f1c2b4e-8d3a-4e5f-9a7b-1c2d3e4f5a6b",
  iss: "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TemperTst", client_id: "4temperclientid0000000000",
  origin_jti: "0d0c2f3e-temper", event_id: "1a2b3c4d-temper", token_use: "access",
  scope: "aws.cognito.signin.user.admin", auth_time: now, jti: "5e6f7a8b-temper", username: "temper-user",
  ...(role ? { role } : {}),
});

export const SHAPES = {
  "clerk-admin": clerk("user_2temperAdmin", "org_alpha", "admin", [3, 3]),
  "clerk-member": clerk("user_2temperMember", "org_alpha", "member", [3, 3]),
  "clerk-no-second-factor": clerk("user_2temperAdmin", "org_alpha", "admin", [3, -1]),
  "firebase-first-user": firebase("Xq8mNzX2dWQpL0pFhT6kYb9cUe12"),
  "firebase-second-user": firebase("Rk3vB7nYs1MaZ4cQe8WdLx0Gt5Ju"),
  "cognito-with-role": cognito("authenticated"),
  "cognito-without-role": cognito(null),
};

export function token(shape) {
  const head = b64({ alg: "RS256", typ: "JWT", kid: jwk.kid });
  const body = b64(SHAPES[shape]);
  return `${head}.${body}.${sign("sha256", Buffer.from(`${head}.${body}`), key).toString("base64url")}`;
}

// node tokens.mjs <shape> prints a token; importing the module prints nothing.
if (process.argv[1] === fileURLToPath(import.meta.url)) console.log(token(process.argv[2]));
