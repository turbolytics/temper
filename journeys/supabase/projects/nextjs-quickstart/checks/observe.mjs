// Write what a part observed, for the runner to compare with expected/<part>.json.
import { writeFileSync } from "node:fs";
import { join } from "node:path";

export function observe(part, value) {
  writeFileSync(join(process.env.TEMPER_OBSERVED, `${part}.json`), JSON.stringify(value, null, 1));
}

// The account the auth parts sign up and sign in with. Each run's database is new.
export const EMAIL = "temper-user@example.com";
export const PASSWORD = "temper-password-1";
