# Supabase and its partners: an integration matrix

Status: design, awaiting approval (2026-12-14)

## Intent

Show whether the first ten minutes of building on Supabase with a partner
actually work, on every Supabase release. Supabase's partner catalog lists 123
partners. It has no "verified" or "official" marking, and each partner page
says "Third-party integrations and docs are managed by Supabase partners." So
nobody checks that these integrations still work. This matrix does.

It has two kinds of buyer, served by one matrix:

- **Supabase's partnerships team:** "a verified badge for catalog partners,
  checked on every release."
- **Each partner** (Prisma, Clerk and the other auth providers):
  "proof that your Supabase integration works."

## Goals

- Three rows first, the ones most likely to break and easiest to explain:
  1. **Next.js quickstart:** Vercel's `with-supabase` template with
     supabase-js, following Supabase's Next.js quickstart.
  2. **Prisma:** migrations, client generation and reads and writes, through a
     direct connection, the pooler's session mode and the pooler's
     transaction mode.
  3. **Third-party auth:** tokens shaped like Clerk's, Firebase Auth's, AWS
     Cognito's and WorkOS's reach row-level security policies correctly.
- Everything runs in Docker, offline, from open-source images. So every
  result can be public.
- One run produces a public matrix page, in the style of the dbt warehouse
  matrix (temper.turbolytics.io/matrices/dbt-warehouses/).
- A cell that differs names the part and shows its output, mechanically:
  the scenario, where it failed, and the log. No causes, no editorializing.

## Non-goals

- **The other five scenarios** (Drizzle, Django and SQLAlchemy, Trigger.dev or
  Windmill, Supabase Wrappers, pgvector with an AI SDK). They come after v1,
  as rows in the same matrix.
- **Supabase Cloud.** Only if Supabase asks.
- **Real hosted auth services.** Clerk, Firebase, Cognito and WorkOS are
  hosted only. None ships a Docker image (Clerk's own testing guides use a
  development instance on Clerk's servers). A real-service column can come
  later, privately, when that partner is a prospect.
- **Watching releases automatically.** v1 pins each release by hand. Release
  watching for the Supabase CLI and its images, supabase-js and each partner
  comes later.

## Anti-goals

- **Auth0.** It's Okta, the user's employer.
- **Partners built on Postgres replication** (change data capture):
  ClickHouse's Supabase integration, PowerSync, Readyset, Bemi and Stacksync.
  They fall under the same rule.
- **A harness gap shown as a Supabase or partner bug.** If our wiring of
  Supabase's containers is why a cell fails, the cell is wrong. Approach A's
  recording exists so this can be checked.
- **Offline tokens presented as the real service.** The third-party auth row
  says plainly that it uses tokens shaped like each provider's, signed with
  our key. It tests Supabase's half of the integration, not the provider's.
- **Checks we invented presented as Supabase's or a partner's own.** Every
  step cites the doc it follows (quote, source URL, date read), as dbt steps
  do today.

## Approaches considered

- **A. Start Supabase's own images as separate containers, with the setup
  recorded from Supabase's command-line tool (chosen).** Before pinning a
  release, run that release's `supabase start` once, outside any cell, and
  record how it starts each container: image digest, environment, start
  command, ports. Commit the recording. The platform starts the same images
  itself, as a component plus companions. It's the stack a developer gets
  locally, with no internet and no Docker access inside a cell. It costs one
  recording script and a new recording per release.
- **B. Run the Supabase CLI inside the cell.** Closest to what users type, but
  the cell would control Docker on the worker, which the platform never
  allows. Not chosen.
- **C. Supabase's self-hosting Docker Compose file.** Documented, but it
  mounts config files, which platform containers can't do, and it differs
  from the local stack developers use. Not chosen.

## Decided

**Where it lives.** In our harness: the recipe, scenarios and runner in temper
(`journeys/supabase/`, beside `journeys/dbt/`), and the matrix, run and page
in temper-platform, as the dbt matrices are.

**The Supabase stack (approach A).**
- A recording script runs a pinned Supabase CLI release, then reads each
  container it started (`docker inspect`): image and digest, environment,
  entrypoint and command, exposed ports, health check. The output is a
  committed file per release, such as
  `journeys/supabase/recordings/cli-<version>.json`.
- Secrets in the recording (JWT secret, service keys) are the CLI's
  published local defaults. The script still replaces them with names, and
  the cell supplies values, so no key is committed as if it were ours.
- The platform starts the containers v1 needs, in dependency order, as one
  component with companions: Postgres, Auth, PostgREST, the API gateway
  (Kong) and the pooler (Supavisor). Storage, Realtime, Studio and the rest
  aren't started until a row needs them.
- Any container that the CLI configures through a mounted file or volume is
  configured by its start command instead, as Trino's and Spark's are. The
  recording shows where that's needed.

**Matrix shape (temper-platform).**
- One product, Supabase. Each variant is one Supabase release, pinned by its
  recording.
- One target: the partner versions (Next.js template commit, supabase-js,
  Prisma), pinned in the runner image.
- Three scenarios, k = 2.

**The answer key.**
- **Prisma:** compares each variant's tables with a reference build on plain
  Postgres, at the same Postgres major version as Supabase's image.
- **Next.js quickstart and third-party auth:** compare with committed expected
  results. Plain Postgres has no API layer, so it can't run them.

**Parts.** Each row reports parts separately, as the dbt feature checks do: a
part that fails doesn't stop the others, and the cell names each part that
differs.

| Row | Parts | Steps a user would type |
|---|---|---|
| Next.js quickstart | Create the `notes` table and rows from Supabase's quickstart. `next build` passes. The notes page renders the rows. Sign up and sign in with the template's auth. A signed-in user's write passes the row-level security policy, and an anonymous write is refused. | `npx create-next-app -e with-supabase` (prebuilt in the image), set the URL and key, `npm run build`, `npm start` |
| Prisma | Each of these through the direct connection, the pooler's session mode and its transaction mode, as Supabase's Prisma guide configures them: `prisma migrate deploy`, `prisma generate`, create, read, update and delete through the client. Transaction mode runs both with and without the `pgbouncer=true` setting the guide gives. | `npx prisma migrate deploy`, `npx prisma generate`, `node` on the guide's client code |
| Third-party auth | For each of Clerk, Firebase Auth, Cognito and WorkOS: a token with the claims that provider's Supabase guide describes is accepted by the API. The guide's own row-level security policy returns that user's rows and hides another user's. A request with no token sees nothing. | API calls with supabase-js, each with the provider's `accessToken` setting |

**Third-party auth, offline.**
- A script signs each provider's token shape with our own key pair.
- Our public key goes where the recording shows the CLI puts a provider's
  keys when that provider is turned on in `config.toml`.
- The page says what this tests: Supabase's handling of each provider's
  documented token, not the provider's service.

**The runner.** A Node runner image in temper, pinned by digest. It holds
Node, the `with-supabase` template at a pinned commit with its dependencies,
supabase-js, Prisma's CLI and engines, and our token script. Cells have no
internet, so nothing downloads at run time. Its steps are argument lists the
platform checks, like dbt's.

**Publishing.** A public page at
`temper.turbolytics.io/matrices/supabase-partners/`, built by the platform from
one run, with the dbt warehouse page's layout: cards, the grid, differences
that expand, and filed issues linked from cells.

**Process.** Every new behavior gets its feature in `temper/features.yml`
first, with a test that fails first. `make test` in temper-platform and
`make check-matrix` in temper pass before each PR. Page words follow the
site's voice: no Temper terms, each term defined before use, vendor claims
sourced.

## Constraints

- No hosted services in any cell. Every image is open source and pinned by
  digest.
- Cells run on an internal network with no internet.
- Platform containers can't mount files or volumes. Configuration goes
  through start commands.
- Results are mechanical: the scenario, where it failed, the log.
- Nothing is filed, posted or sent to Supabase or a partner without the
  user's sign-off. Search the tracker for duplicates first.

## Left to the builder

1. **Which Supabase releases are the columns.** My call: the current Supabase
   CLI release and the two before it, so the page shows "checked on every
   release" from day one. Change it if three columns cost too much run time.
2. **How the runner reports a part.** For example, one step per part with
   `keep_going`, as the dbt feature checks do, writing what it observed (rows,
   HTTP status, error text) to a file the comparison reads.
3. **How the pooler's two modes run.** For example, two Supavisor companions,
   one per mode, each from the recording, or one Supavisor with two pools if
   the release supports it.
4. **Which Postgres roles Prisma uses.** Supabase's Prisma guide creates a
   dedicated `prisma` user. Follow the guide at the pinned date.
5. **Each provider's token claims and policy.** Port them from Supabase's guide
   for that provider, cited per part. Where a guide and the provider's own
   docs disagree, follow Supabase's guide and note the other.
6. **How the Next.js parts drive the app.** HTTP requests to the built app's
   pages and the template's auth routes, with no browser if the template
   allows it.

## Done when

- A k = 2 run fills every cell.
- Every differing part names what differed and shows its output, and has been
  checked by hand against the recording, so no harness gap remains.
- The public page builds from that run, and contains no hosted service.
