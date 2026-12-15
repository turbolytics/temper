# Supabase partner matrix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A public matrix of three Supabase partner integrations (Next.js
quickstart, Prisma, third-party auth) on three local Supabase releases, k = 2,
published at `temper.turbolytics.io/matrices/supabase-partners/`.

**Architecture:** A recording script captures how each pinned Supabase CLI
release starts its containers. A generator turns each recording into Compose
services the platform imports as one component with companions. A new `app`
runner in the shared oracle runs each scenario's user commands in a Node
project baked into the runner image, and compares what each part observed with
committed expected results.

**Tech Stack:** Python 3.12 (oracle, pytest), Node 22 (Next.js, supabase-js,
Prisma, jose), Docker Compose, Django (temper-platform), Go templates (site).

**Spec:** `docs/superpowers/specs/2026-12-14-supabase-partner-matrix-design.md`

## Global Constraints

- Every image is open source and pinned by digest. No hosted service in any cell.
- Cells run on an internal network with no internet. Nothing downloads at run time.
- Platform containers can't mount files or volumes. Configuration goes through environment and start commands.
- Every scenario step cites the doc it follows: `quote`, `source` URL, `read` date.
- Results are mechanical: the scenario, where it failed, the log. No causes, no editorializing, on the page or in commits.
- Leave out Auth0 and every replication-based partner (ClickHouse's Supabase integration, PowerSync, Readyset, Bemi, Stacksync).
- The auth row says plainly that it uses tokens shaped like each provider's, signed with our key.
- New behavior gets its feature in `temper/features.yml` first, with a test that fails first. `make test` (temper-platform) and `make check-matrix` (temper) pass before each PR.
- Page and doc prose: Google tech-writing style, no semicolons, no Temper terms, they/them, vendor claims sourced.
- Git: worktrees, no stacked PRs, push over HTTPS with `-c credential.helper='!gh auth git-credential'`, the user merges. Nothing filed or posted externally without sign-off.

## Rulings made while planning

- **Ruling: no plain Postgres column.** The spec says Prisma compares with a
  reference build on plain Postgres. The platform's reference is a column, and
  a Postgres column can't run the other two rows. So every row uses committed
  expected results. Prisma's are produced by a script that runs the Prisma
  scenario on plain Postgres 17 (Task 6), and that script and the image
  digest are its provenance. Cost if wrong: a Postgres change between
  recordings isn't caught until the script runs again.
- **Ruling: one component per Supabase release.** A platform track maps to one
  image, and companions belong to the component, so each release is its own
  component (`supabase-<version>`) with its own companions. No model change.
- **Ruling: Supabase code shares the dbt runner image and oracle.** The
  platform runs one runner image. Supabase's data (recordings, subjects,
  scenarios, projects) lives in `journeys/supabase/`, which the image build
  reaches as a second build context (`additional_contexts`). The `app` runner
  code lives in the shared oracle, and its features in
  `journeys/dbt/temper/features.yml` beside `runner.client`.

## Review Focus

1. A recording that carries a real secret or a host path: the generator must
   refuse a volume or bind mount, and replace every key with a name (Task 1 test).
2. A part whose check script crashes before writing its observed file: the cell
   must name that part as differing with the step's output, not crash (Task 4 test).
3. A step that fails early: later parts with `keep_going` still run and compare
   (Task 4 test).
4. Secrets in output: the anon and service keys never reach the ledger, even
   when a step prints them (Task 4 test).
5. Two pooler companions in one cell: both must be reachable by distinct aliases,
   and the transaction-mode URL must never point at the session pooler (Task 2 test).

---

### Task 1: Record how a Supabase CLI release starts its containers

**Files:**
- Create: `journeys/supabase/record/record.py`, `journeys/supabase/record/README.md`
- Create: `journeys/supabase/recordings/cli-<version>.json` (three files, Step 6)
- Test: `journeys/supabase/record/test_record.py`, fixture `journeys/supabase/record/testdata/inspect.json`

**Interfaces:**
- Produces: `recording_from_inspect(inspect: list[dict], version: str) -> dict` returning
  `{"cli": version, "services": [{"name", "image" (repo@sha256), "env": {k: v}, "entrypoint": [..], "command": [..], "ports": [..], "healthcheck": {..} | None}]}`.
  `name` is the CLI's service name without the project prefix (`db`, `auth`, `rest`, `kong`, `pooler`, ...).
- Produces: `SECRET_ENV: dict[str, str]`, each secret value the CLI publishes as a local default mapped to its name (`JWT_SECRET`, `ANON_KEY`, `SERVICE_ROLE_KEY`, plus any others the recording shows). In the recording, each value becomes `${NAME}`.
- Produces: `key_settings(plain: dict, with_provider: dict) -> list[tuple[str, str]]`, the `(service, env)` pairs whose values differ between a recording without and with a third-party provider turned on.

- [ ] **Step 1: Capture a fixture.** With Docker running, `npx supabase@<latest> init && npx supabase@<latest> start` in a scratch dir, then `docker inspect $(docker ps -q --filter label=com.supabase.cli.project)`. Save to `testdata/inspect.json` with every key value replaced by `fixture-<NAME>`. `npx supabase stop --no-backup` after.

- [ ] **Step 2: Write the failing tests**

```python
def test_every_image_is_pinned_by_digest():
    rec = recording_from_inspect(load("inspect.json"), "2.x.y")
    assert all("@sha256:" in s["image"] for s in rec["services"])

def test_secrets_become_names():
    blob = json.dumps(recording_from_inspect(load("inspect.json"), "2.x.y"))
    assert "fixture-" not in blob and "${JWT_SECRET}" in blob

def test_a_volume_or_bind_mount_is_refused():
    inspect = load("inspect.json")
    inspect[0]["Mounts"] = [{"Type": "bind", "Source": "/Users/x", "Destination": "/etc/x"}]
    with pytest.raises(ValueError, match="mount"):
        recording_from_inspect(inspect, "2.x.y")

def test_key_settings_finds_where_provider_keys_go():
    plain = {"services": [{"name": "rest", "env": {"PGRST_JWT_SECRET": "${JWT_SECRET}"}}]}
    withp = {"services": [{"name": "rest", "env": {"PGRST_JWT_SECRET": "{\"keys\":[...]}"}}]}
    assert key_settings(plain, withp) == [("rest", "PGRST_JWT_SECRET")]
```

`test_a_volume_or_bind_mount_is_refused` is the first Review Focus line. If the CLI's own containers use mounts (Step 1 shows), the recording keeps them under `"mounts"` for Task 2 to replace by start commands, and the test instead asserts that no mount `Source` under the user's home reaches the recording.

- [ ] **Step 3: Run them.** `cd journeys/supabase/record && python -m pytest -q`. Expected: FAIL, `record` has no `recording_from_inspect`.

- [ ] **Step 4: Implement `record.py`.** Pure functions above, plus `main(version)`: runs `npx supabase@<version>` init/start in a temp dir, inspects, writes `recordings/cli-<version>.json`, stops. Image digests come from `RepoDigests`.

- [ ] **Step 5: Run the tests.** Expected: PASS.

- [ ] **Step 6: Record three releases.** The current Supabase CLI release and the two before it, from `gh release list -R supabase/cli`. Also record the latest once more with `[auth.third_party.firebase] enabled = true, project_id = "temper-test"` and commit `key_settings` output to `recordings/third-party-keys.json`. If the CLI can't start with a third-party provider offline, record it with the internet available (this runs outside any cell).

- [ ] **Step 7: Commit.**

```bash
git add journeys/supabase/record journeys/supabase/recordings
git commit -m "journeys/supabase: record how three Supabase CLI releases start their containers"
```

### Task 2: Compose services from a recording

**Files:**
- Create: `journeys/supabase/record/compose.py`, `journeys/supabase/compose.yml` (generated), `journeys/supabase/keys/test-jwks.json` (public), `journeys/supabase/projects/third-party-auth/test-key.jwk.json` (private, test only)
- Create: `journeys/supabase/dev.sh`
- Test: `journeys/supabase/record/test_compose.py`

**Interfaces:**
- Consumes: Task 1's recording format and `recordings/third-party-keys.json`.
- Produces: `compose_services(rec: dict, prefix: str, jwks: str) -> dict[str, dict]`, Compose services for `db`, `auth`, `rest`, `pooler_session`, `pooler_transaction` and `kong`, named `<prefix>_<name>` (prefix `sb<major>_<minor>_<patch>`, e.g. `sb2_65_4`). `kong` lists every other service in `depends_on`, in start order, because the platform's importer only reads the component's own `depends_on`.
- Produces: the committed `compose.yml`, all three releases, each with `healthcheck` on every service.

- [ ] **Step 1: Write the failing tests**

```python
def test_no_service_mounts_anything():
    svcs = compose_services(load_rec(), "sb2_65_4", JWKS)
    assert not any("volumes" in s or "tmpfs" in s for s in svcs.values())

def test_kong_depends_on_everything_in_start_order():
    svcs = compose_services(load_rec(), "sb2_65_4", JWKS)
    assert svcs["sb2_65_4_kong"]["depends_on"][0] == "sb2_65_4_db"
    assert set(svcs["sb2_65_4_kong"]["depends_on"]) == {f"sb2_65_4_{n}" for n in
        ("db", "auth", "rest", "pooler_session", "pooler_transaction")}

def test_the_two_poolers_run_different_modes():
    svcs = compose_services(load_rec(), "sb2_65_4", JWKS)
    s, t = svcs["sb2_65_4_pooler_session"], svcs["sb2_65_4_pooler_transaction"]
    assert mode_of(s) == "session" and mode_of(t) == "transaction"

def test_the_test_key_goes_where_the_cli_puts_provider_keys():
    svcs = compose_services(load_rec(), "sb2_65_4", JWKS)
    for service, env in load_json("recordings/third-party-keys.json"):
        assert JWKS_KID in svcs[f"sb2_65_4_{service}"]["environment"][env]
```

`mode_of` reads the pooler's mode where the recording shows Supavisor takes it. A mounted config file from Task 1 becomes a `sh -c 'cat > <path> <<EOF ... EOF; exec <original entrypoint>'` command.

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement `compose.py`** and its `main()` that writes `compose.yml` for every recording. Generate the test key pair once (`node -e` with jose, RS256, `kid: temper-test`) and commit both halves, each file's header saying it signs offline test tokens only.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Bring one release up by hand.** `journeys/supabase/dev.sh up sb2_65_4` runs `docker compose up -d --wait sb2_65_4_kong`. Then from a container on the same network: `curl -s -o /dev/null -w '%{http_code}' -H "apikey: $ANON_KEY" http://sb2_65_4_kong:8000/rest/v1/` gives `200`, and `psql` through each pooler runs `select 1`. If two Supavisors can't share one database, use one Supavisor with both pools if the release supports it, and ledger the ruling. `dev.sh down` after.
- [ ] **Step 6: Commit.** `git commit -m "journeys/supabase: Compose services for each recorded release, no mounts"`

### Task 3: The runner image holds the Supabase projects

**Files:**
- Modify: `journeys/dbt/recipe/runner/Dockerfile`, `journeys/dbt/compose.yml` (runner build: `additional_contexts: {supabase: ../supabase}`)
- Create: `journeys/supabase/projects/{nextjs-quickstart,prisma,third-party-auth}/package.json` and `package-lock.json`
- Create: `journeys/supabase/subjects/supabase-<version>.yml` (three)
- Create: `journeys/dbt/recipe/oracle/journeys/app/__init__.py`, `journeys/dbt/recipe/oracle/journeys/app/env.py`
- Test: `journeys/dbt/recipe/oracle/tests/test_app_env.py`

**Interfaces:**
- Produces: subject YAML `{id: supabase-2.65.4, label, component: supabase-2-65-4, connect: {via: compose, service: sb2_65_4_kong, hosts: {db, pooler_session, pooler_transaction, kong}, ports: {...}}, secret_env: [ANON_KEY, SERVICE_ROLE_KEY]}`.
- Produces: `app_env(connect: dict, secrets: dict) -> dict[str, str]` with `SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` (or the name the pinned template reads), `SUPABASE_SERVICE_ROLE_KEY`, `DATABASE_URL_DIRECT`, `DATABASE_URL_SESSION`, `DATABASE_URL_TRANSACTION`.
- Produces: the image path `/projects/supabase/<project>` with `node_modules` installed, and Prisma's engines for the image's platform.

- [ ] **Step 1: Write the failing test**

```python
def test_each_url_points_at_its_own_host():
    env = app_env(CONNECT, {"ANON_KEY": "a", "SERVICE_ROLE_KEY": "s"})
    assert "sb2_65_4_pooler_transaction" in env["DATABASE_URL_TRANSACTION"]
    assert "sb2_65_4_pooler_session" in env["DATABASE_URL_SESSION"]
    assert "sb2_65_4_db" in env["DATABASE_URL_DIRECT"]
    assert env["SUPABASE_URL"] == "http://sb2_65_4_kong:8000"
```

This pins the fifth Review Focus line. User names and ports follow Supabase's Prisma guide at the read date (a `prisma` user, the pooler's tenant-qualified user name).

- [ ] **Step 2: Run it.** Expected: FAIL.
- [ ] **Step 3: Implement `env.py`.**
- [ ] **Step 4: Run it.** Expected: PASS.
- [ ] **Step 5: Add the image stage.** A `node:22-slim` stage `supabase-apps` that copies `--from=supabase projects/` and runs `npm ci` in each. The Next.js project is Vercel's `with-supabase` example at a pinned `vercel/next.js` commit (sparse checkout, SHA in a comment), plus our overlay files. The final stage copies `/projects/supabase` and the Node runtime it already copies for the client. Build: `docker compose -f journeys/dbt/compose.yml build runner`. Expected: builds, and `docker run --rm --network none <image> sh -c 'cd /projects/supabase/prisma && npx prisma --version'` prints versions with no download.
- [ ] **Step 6: Commit.** `git commit -m "runner: Supabase projects and the app runner's environment"`

### Task 4: The `app` runner in the oracle

**Files:**
- Modify: `journeys/dbt/temper/features.yml` (add `runner.app` first)
- Create: `journeys/dbt/recipe/oracle/journeys/app/run.py`, `journeys/dbt/recipe/oracle/journeys/app/compare.py`
- Modify: `journeys/dbt/recipe/oracle/journeys/cli_cell.py` (dispatch `runner == "app"`)
- Test: `journeys/dbt/recipe/oracle/tests/test_app_run.py`

**Interfaces:**
- Consumes: `app_env` (Task 3), `journeys.run.CellResult`, `RunResult`, `write_ledger`, `_redact`, `runner_io.output_tail`, `runner_io.run_with_timeout`.
- Produces: `compare_observed(got: dict | None, want: dict) -> dict` returning `{"equal": bool, "difference": str | None, "rule": None}`. `difference` names the first differing key path and both values, or "no result written".
- Produces: `app_cell(spec: dict, out: str, exec_step=None) -> CellResult` and `main_cell(spec: dict, out: str, reference) -> int`. Steps run in `/projects/supabase/<implementation.project>` with `app_env` plus `TEMPER_OBSERVED=<out>/observed`. A check writes `<TEMPER_OBSERVED>/<part>.json`. `RunResult.outputs` is keyed by part, as feature checks are.
- Feature text: `runner.app`: "A platform cell whose implementation's runner is app runs a scenario's commands in a Node project in the runner image, against a Supabase release's containers. Each part writes what it observed, which is compared with the project's committed expected results. A step that fails stops only its own part."

- [ ] **Step 1: Write the failing tests**

```python
def test_each_part_compares_its_observed_with_expected(tmp_path): ...
    # two parts, one equal, one with a different value → outputs[p1].equal, not outputs[p2].equal,
    # difference names the key path and both values
def test_a_failing_step_stops_only_its_part(tmp_path): ...
    # step 1 (part a) exits 1, step 2 (part b, keep_going) writes its file → a differs with the
    # step's output tail in evidence, b compares, ending names step 1
def test_a_check_that_writes_nothing_is_a_difference_not_a_crash(tmp_path): ...
    # exit 0, no observed file → outputs[part] == {"equal": False, "difference": "no result written", ...}
def test_keys_never_reach_the_ledger(tmp_path): ...
    # a step prints the anon and service keys → neither appears in ledger.jsonl
def test_cli_cell_runs_an_app_scenario(tmp_path, monkeypatch): ...
    # cli_cell.main with runner "app" calls journeys.app.run.main_cell
```

`exec_step` is injected so tests don't start Node: `exec_step(cmd, cwd, env, timeout) -> (exit_code, output)`, writing observed files as a real check would.

- [ ] **Step 2: Run them.** `make -C journeys/dbt oracle-test` (or the scratch `oracle-test.sh`). Expected: FAIL, no `journeys.app.run`.
- [ ] **Step 3: Implement `compare.py` and `run.py`, then the dispatch in `cli_cell.main`.**
- [ ] **Step 4: Run the whole oracle suite.** Expected: all pass (383 plus the new ones).
- [ ] **Step 5: Commit.** `git commit -m "oracle: the app runner, parts compared with expected results"`

### Task 5: Row 1, the Next.js quickstart

**Files:**
- Create: `journeys/supabase/scenarios/nextjs-quickstart.yml`
- Create: `journeys/supabase/projects/nextjs-quickstart/{supabase/migrations/0001_notes.sql, app/notes/page.tsx, checks/*.mjs, expected/*.json, PARTS.md}`
- Modify: `journeys/dbt/temper/features.yml` (`supabase.nextjs_quickstart` first)

**Interfaces:**
- Consumes: the `app` runner (Task 4). Scenario fields as dbt journeys: `id, name, why, source, commit, project, answer_key: expected, steps[{phase, cmd, quote, source, read, part, keep_going}]`.
- Parts, one expected file each: `notes-table` (the quickstart's SQL ran), `build` (`npm run build` exit 0), `notes-page` (rows the page renders), `sign-up`, `sign-in`, `rls-signed-in-write`, `rls-anonymous-write`.

- [ ] **Step 1:** Add the feature, then write `expected/*.json` by hand from Supabase's Next.js quickstart and the template's README, read the day you write them. Each file states its source in `PARTS.md` (mechanical: part, source, nothing else).
- [ ] **Step 2:** Write the checks. Each is a short `.mjs` that does one thing a user does (fetch the notes page and read its rows, call the template's sign-up route, insert with supabase-js signed in and anonymous) and writes `$TEMPER_OBSERVED/<part>.json`. Observed values exclude anything run-specific (ids, timestamps, tokens).
- [ ] **Step 3:** Run it on one release: `journeys/supabase/dev.sh run sb2_65_4 nextjs-quickstart`. Expected: every part equal. A part that differs is checked by hand against its output before anything else: a harness gap is fixed, a real difference stays.
- [ ] **Step 4:** Run it twice more on the same release. Expected: the same outcome each time.
- [ ] **Step 5: Commit.** `git commit -m "journeys/supabase: the Next.js quickstart row"`

### Task 6: Row 2, Prisma through every connection path

**Files:**
- Create: `journeys/supabase/scenarios/prisma.yml`, `journeys/supabase/projects/prisma/{prisma/schema.prisma, prisma/migrations/, checks/crud.mjs, expected/*.json, PARTS.md}`
- Create: `journeys/supabase/record/expected_from_postgres.sh`
- Modify: `journeys/dbt/temper/features.yml` (`supabase.prisma` first)

**Interfaces:**
- Parts, for each path `direct`, `session`, `transaction`, `transaction-no-pgbouncer-flag`: `<path>-migrate`, `<path>-generate`, `<path>-crud`. Each path's step sets `DATABASE_URL` from Task 3's variable for it. `transaction` adds the `pgbouncer=true` setting Supabase's Prisma guide gives. `transaction-no-pgbouncer-flag` omits it.

- [ ] **Step 1:** Add the feature. Write the schema and migration from Supabase's Prisma guide, with its `prisma` user setup as the first step.
- [ ] **Step 2:** Write `expected_from_postgres.sh`: runs the scenario's steps against `postgres:17@sha256:<digest>` with one `DATABASE_URL` for every path, and writes `expected/*.json`. Its header names the image digest. Run it. Expected: every part writes a file.
- [ ] **Step 3:** Run the row on one release. Expected: outcomes stable across three runs. Every differing part checked by hand against its output.
- [ ] **Step 4: Commit.** `git commit -m "journeys/supabase: the Prisma row, expected results from plain Postgres 17"`

### Task 7: Row 3, third-party auth token shapes

**Files:**
- Create: `journeys/supabase/scenarios/third-party-auth.yml`, `journeys/supabase/projects/third-party-auth/{supabase/migrations/0001_policies.sql, tokens.mjs, checks/*.mjs, expected/*.json, PARTS.md}`
- Modify: `journeys/dbt/temper/features.yml` (`supabase.third_party_auth` first)

**Interfaces:**
- Consumes: `projects/third-party-auth/test-key.jwk.json` (Task 2).
- Produces: `tokens.mjs <provider> <user>` printing a token with the claims that provider's Supabase guide describes, signed RS256 with `kid: temper-test`. Providers: `clerk`, `firebase`, `cognito`, `workos`.
- Parts, for each provider: `<provider>-accepted`, `<provider>-own-rows`, `<provider>-other-rows-hidden`. Plus `no-token-sees-nothing`.

- [ ] **Step 1:** Add the feature. Port each provider's claims and row-level security policy from Supabase's guide for it, cited per part in `PARTS.md`. Where the provider's own docs disagree, follow Supabase's guide and record the other in `PARTS.md` as a source line.
- [ ] **Step 2:** Write `expected/*.json` by hand from those guides.
- [ ] **Step 3:** Run the row on one release, three times. Expected: stable outcomes, every differing part checked by hand.
- [ ] **Step 4: Commit.** `git commit -m "journeys/supabase: the third-party auth row, offline token shapes"`
- [ ] **Step 5:** Run `make check-matrix` and the oracle suite. Push and open the temper PR. Expected: both pass.

### Task 8: Platform: the app runner and the Supabase import

**Files (temper-platform, its own worktree from main):**
- Modify: `temper/features.yml` (`runner.app`, `import.supabase_journeys` first)
- Modify: `core/runners.py` (`RUNNERS["app"] = {"programs": {"npm", "npx", "node"}, "reserved_flags": set()}`)
- Create: `core/management/commands/import_supabase_journeys.py`
- Test: `core/tests/test_runners.py`, `core/tests/test_import_supabase_journeys.py`

**Interfaces:**
- Consumes: temper's `journeys/supabase/{compose.yml, subjects/, scenarios/}`.
- Produces: one `Component` per subject (`supabase-2-65-4`, kind image, `connect.service` from its kong service with `companions` from `depends_on`, `secret_env` from the subject), one track per component mapped to the kong image digest, one `Scenario` per scenario with implementation `app` (`runner="app"`, `answer_key="expected"`, approved on import as the dbt importer does).

- [ ] **Step 1: Write the failing tests**

```python
def test_app_steps_run_only_node_programs():
    assert validate_steps("app", [{"cmd": ["npm", "run", "build"]}]) == []
    assert validate_steps("app", [{"cmd": ["bash", "-c", "x"]}])  # refused

def test_import_makes_one_component_per_release_with_its_companions(tmp_path): ...
    # companions are db, auth, rest, pooler_session, pooler_transaction in that order, each pinned
def test_import_refuses_a_service_with_a_mount(tmp_path): ...
def test_running_the_import_twice_changes_nothing(tmp_path): ...
```

- [ ] **Step 2: Run them.** `make test`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** Reuse `service_definition` and the companion loop from `import_dbt_journeys.py` by moving them to a shared module, not by copying.
- [ ] **Step 4: Run `make test`.** Expected: all pass.
- [ ] **Step 5: Commit, push, open the PR.** `git commit -m "Platform: the app runner and the Supabase journeys import"`

### Task 9: Run the matrix and publish the page

**Files:**
- Scratch: `supabase_setup.py` (like `warehouses_setup.py`: product `supabase-partners`, role `supabase`, three variants, one target, matrix k = 2, `publish_as: supabase-partners`)
- Create (temper-platform): `site/matrices/supabase-partners/{words.json, page.json, grid.png}`
- Modify (temper-platform): `findings/` only if an issue is filed later, with the user's sign-off

- [ ] **Step 1:** After both PRs merge, rebuild the runner image, import, set up the matrix, and confirm the plan has 9 ready cells and none unrunnable.
- [ ] **Step 2:** Start the run (k = 2). Expected: 18 executions, every attempt pair agreeing.
- [ ] **Step 3:** Check every differing part by hand against its output and the recording. A harness gap is fixed and the row rerun. Record nothing about causes.
- [ ] **Step 4:** Write `words.json`: the lead says what ran (three Supabase releases, three rows, nine cells, each run twice), counts that match and differ, and that the auth row uses tokens shaped like each provider's signed with our key. No causes.
- [ ] **Step 5:** Build the site locally and review it at `http://127.0.0.1:8485/matrices/supabase-partners/`. Expected: the grid, expandable differences, no hosted service named as tested.
- [ ] **Step 6:** Commit, push, open the platform PR, and give the user the local link.

---

# Part 2: the other five rows

**Spec:** `docs/superpowers/specs/2026-12-14-supabase-partner-matrix-rows-4-8-design.md`. Global Constraints above still hold.

### Task 10: Recorded network aliases reach every service

- temper: `compose.py` writes each service's recorded aliases under `networks.default.aliases`; test `test_each_service_keeps_its_recorded_aliases`.
- temper-platform (#73's branch): `compose_services.service_definition` carries `aliases`; the executor adds one `--network-alias` per alias after the service's own name. Tests: `test_a_service_gets_every_recorded_alias` (unit), the import test asserts `db` is among the database's aliases.
- Check: `dev.sh check` still answers; a container on the network resolves `db`.

### Task 11: Drizzle row

- `projects/drizzle`: the guide's `schema.ts` and `db.ts` verbatim, `drizzle.config.ts` from drizzle-kit's docs, lock from the guide's install commands, `checks/crud.ts <path>`.
- Parts: `drizzle-kit-push` (transaction pooler, the guide's DATABASE_URL), `crud-transaction` (`prepare: false`, the guide's db.ts), `crud-transaction-prepared` (`prepare: true`), `crud-session`, `crud-direct`.
- `record/expected_from_postgres.sh drizzle` writes expected results from plain Postgres 17.12 (generalize the script to take a project).
- Feature `supabase.drizzle`. Three local offline runs on one release, stable.

### Task 12: Wrappers row

- Runner image: stripe-mock 0.188.0 binary, the BigQuery emulator binary Supabase's wrapper CI builds, firebase-tools and its emulators (Java is already in the image), each pinned.
- `projects/wrappers`: a serve step per stand-in (`node stand-ins/<name>.mjs`), seed data through each stand-in's own API, SQL from Supabase's wrapper docs with the CI's emulator options, checks comparing each foreign table's rows with the stand-in's own answer.
- Parts per wrapper: `<name>-server` (extension, wrapper, server, foreign table) and `<name>-read`. Stripe: customers and products. Firebase: auth users and a Firestore collection. BigQuery: one table.
- Feature `supabase.wrappers`.

### Task 13: pgvector row

- `projects/pgvector`: Supabase's embeddings guide with the model baked into the image; parts `extension`, `table`, `store-embeddings`, `similarity-order`; expected order committed.
- Feature `supabase.pgvector`.

### Task 14: Django and SQLAlchemy row

- Runner image: a Python environment with Django, SQLAlchemy and psycopg, pinned. Platform and oracle: `python` joins the app runner's programs (test first).
- `projects/django-sqlalchemy`: a Django project (migrate, ORM CRUD) and a SQLAlchemy script; parts per connection path, with and without each project's documented pooler settings. Expected from plain Postgres 17.12.
- Feature `supabase.django_sqlalchemy`.

### Task 15: Windmill row

- Try self-hosted Windmill offline: server, worker, its own database, a PostgreSQL or Bun job writing to Supabase. If any part needs the internet, leave the row out and ledger why.

### Task 16: Run and publish

- Re-import, add the scenarios to the matrix, run k = 2, check every differing part by hand, update words.json and the page PR (#74), and the PRs' descriptions.
