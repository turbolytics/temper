# Third-party auth: parts

Each token is shaped like the provider's and signed with our test key
(`test-key.jwk.json`). Its public half is where the Supabase CLI puts a
provider's keys (`../../recordings/third-party-keys-<version>.json`). No
provider's service is involved. The client is built as each guide builds it:
`createClient(url, publishable key, { accessToken })`. Supabase's local
config offers Firebase, Auth0, Cognito and Clerk. Auth0 is left out.

## Token shapes

| Shape | Claims from | Role claim from |
|---|---|---|
| `clerk-*` | [Clerk session tokens, version 2](https://clerk.com/docs/guides/sessions/session-tokens) (`sub`, `sid`, `o`, `fva`, `v`) | [Supabase's Clerk guide](https://supabase.com/docs/guides/auth/third-party/clerk#manually-configuring-your-clerk-instance) |
| `firebase-*` | [Firebase ID tokens](https://firebase.google.com/docs/auth/admin/verify-id-tokens#verify_id_tokens_using_a_third-party_jwt_library) (`iss`, `aud`, `sub`, `user_id`, `firebase`) | [Supabase's Firebase guide](https://supabase.com/docs/guides/auth/third-party/firebase-auth) |
| `cognito-*` | [Cognito access tokens](https://docs.aws.amazon.com/cognito/latest/developerguide/amazon-cognito-user-pools-using-the-access-token.html) (`sub`, `iss`, `token_use`, `client_id`, `username`) | [Supabase's Cognito guide](https://supabase.com/docs/guides/auth/third-party/aws-cognito#use-a-pre-token-generation-trigger-to-assign-the-authenticated-role) |

## Parts

`supabase/setup.sql` holds each guide's SQL. The Clerk part is the guide's
example migration, verbatim. CLI 3.x revokes the Data API's default
privileges, so the file grants each table to `authenticated`.

| Part | Token | Request | Source |
|---|---|---|---|
| `setup` | none | `supabase/setup.sql` as postgres | the guides below |
| `clerk-select-own-organization` | member of `org_alpha` | select `secured_table` | [Clerk guide](https://supabase.com/docs/guides/auth/third-party/clerk#example-check-user-organization-role) |
| `clerk-admin-insert` | admin of `org_alpha` | insert a row for `org_alpha` | [Clerk guide](https://supabase.com/docs/guides/auth/third-party/clerk#example-check-user-organization-role) |
| `clerk-member-insert-refused` | member of `org_alpha` | insert a row for `org_alpha` | [Clerk guide](https://supabase.com/docs/guides/auth/third-party/clerk#example-check-user-organization-role) |
| `clerk-no-second-factor-sees-nothing` | admin, `fva` second factor `-1` | select `secured_table` | [Clerk guide](https://supabase.com/docs/guides/auth/third-party/clerk#example-check-user-has-passed-second-factor-verification) |
| `firebase-own-rows` | first user | select `firebase_notes` | [Firebase guide](https://supabase.com/docs/guides/auth/third-party/firebase-auth#write-rls-policies-for-firebase-users) |
| `firebase-other-users-rows-hidden` | second user | select `firebase_notes` | [Firebase guide](https://supabase.com/docs/guides/auth/third-party/firebase-auth#write-rls-policies-for-firebase-users) |
| `cognito-role-claim-is-authenticated` | with `role: authenticated` | `rpc("whoami")` | [Cognito guide](https://supabase.com/docs/guides/auth/third-party/aws-cognito#use-a-pre-token-generation-trigger-to-assign-the-authenticated-role) |
| `cognito-no-role-claim-is-anon` | no `role` claim | `rpc("whoami")` | [Cognito guide](https://supabase.com/docs/guides/auth/third-party/aws-cognito#use-a-pre-token-generation-trigger-to-assign-the-authenticated-role) |

HTTP statuses in the expected results follow PostgREST's documented responses:
201 for an insert, 403 with code 42501 for a row-level security violation.
