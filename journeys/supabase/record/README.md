# Recording a Supabase release

The Supabase matrix runs Supabase's own local stack, the one `supabase start`
gives a developer, inside the platform's cells. A cell can't run the Supabase
CLI, because the CLI starts containers itself. So each release is recorded once,
outside any cell, and the platform starts what the recording says.

```sh
python record.py 3.6.0                 # writes ../recordings/cli-3.6.0.json
python record.py 3.6.0 --third-party   # also writes ../recordings/third-party-keys-<version>.json
```

## What a recording holds

The CLI starts about 15 containers. The matrix keeps six, in start order:
`db`, `inbucket`, `auth`, `rest`, `pooler` and `kong`. For each one, the
recording holds:

- its image, pinned by digest
- its environment, entrypoint, command, user and working directory
- its health check and network aliases
- the files the CLI copied into it before it started, by path and SHA-256

A file the CLI copied in was created before the container started. A file the
service wrote itself was created after. `copied_paths` compares each new file's
creation time with the container's start time to tell them apart. Docker's
`extract-to-dir` events say which containers got files at all.

## Derived images

The CLI does more than start containers. After Postgres starts, it runs
one-off setup jobs and SQL against it (`db-setup.ts` in the CLI). The
recording doesn't port that code. It keeps the result instead:

- **`db`:** the upstream image plus the data directory the CLI's setup
  produced, and the pgsodium key the CLI copied in.
- **`kong` and `pooler`:** the upstream image plus the files the CLI copied
  in (Kong's routing file and TLS pair, the pooler's tenant).

Each derived image is pushed to the worker's local registry
(`localhost:5000/temper-supabase-<service>:<version>`) and pinned by digest in
the recording. `auth`, `rest` and `inbucket` run their upstream images.

## Names and keys

The CLI's project is named after the release (`sb3_6_0`), so each container's
name (`supabase_db_sb3_6_0`) is also its Compose service name. Nothing in an
environment or a copied file is rewritten.

The keys in a recording (the JWT secret, the anon and service role keys) are
the CLI's published local defaults, the same for every developer. No other
secret is recorded.
