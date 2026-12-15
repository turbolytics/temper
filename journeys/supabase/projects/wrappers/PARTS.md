# Supabase Wrappers: parts

Each wrapper is created as Supabase's wrapper docs show
(supabase/wrappers `docs/catalog/stripe.md` and `firebase.md`, read
2026-12-14), against the stand-ins Supabase's wrapper CI runs
(`wrappers/.ci/docker-compose-native.yaml`). The stand-ins run in the runner,
and the database reaches them by the runner's host name. The options pointing
at them are the ones Supabase's wrapper tests use: Stripe's `api_url`, and
Firebase's `access_token 'owner'` and each table's `base_url`.

The expected results are what each stand-in returns when asked directly
(`node checks/read.mjs <part> direct`), recorded once with stripe-mock 0.188.0
and firebase-tools 11.24.1, the versions Supabase's CI pins.

| Part | Step | Source |
|---|---|---|
| `stripe-server` | the extension, the wrapper, the server, and `import foreign schema` for customers and products | [Stripe wrapper docs](https://supabase.com/docs/guides/database/extensions/wrappers/stripe) |
| `stripe-customers` | `stripe.customers` rows equal stripe-mock's `/v1/customers` | [Stripe wrapper docs](https://supabase.com/docs/guides/database/extensions/wrappers/stripe) |
| `stripe-products` | `stripe.products` rows equal stripe-mock's `/v1/products` | [Stripe wrapper docs](https://supabase.com/docs/guides/database/extensions/wrappers/stripe) |
| `firebase-server` | the extension, the wrapper, the server, `firebase.users` and `firebase.docs` | [Firebase wrapper docs](https://supabase.com/docs/guides/database/extensions/wrappers/firebase) |
| `firebase-users` | `firebase.users` emails equal the Auth emulator's users | [Firebase wrapper docs](https://supabase.com/docs/guides/database/extensions/wrappers/firebase) |
| `firebase-docs` | `firebase.docs` equal the Firestore emulator's `user-profiles` documents | [Firebase wrapper docs](https://supabase.com/docs/guides/database/extensions/wrappers/firebase) |

## Not in this row

BigQuery. Its wrapper reads the BigQuery emulator correctly when the database
can reach the internet. With no route out, creating the wrapper's client fails
(`create client failed: Tonic transport error`), even with `api_endpoint` set
to the emulator. Every cell here runs with no route out.
