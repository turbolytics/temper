# Parquet compatibility snapshot: design

Date: 2026-11-28. Status: draft for approval.

## Intent

Every data engine says it reads and writes Parquet. Nobody tests whether a file
written by one engine reads back correctly in another. The Apache Parquet site
keeps an [implementation status table](https://parquet.apache.org/docs/file-format/implementationstatus/),
but each project fills in its own row, and the engines vendors sell (Spark,
Trino, Velox, ClickHouse) are not on it. We build a tested version of that
table: a snapshot of Parquet compatibility in 2026.

Why: it is a sales asset. A reader that returns the wrong value for a file
another engine wrote is a silent wrong answer, the kind of finding that gets a
vendor's attention. We pick implementations by who pays for the engine, not by
library popularity:

| Implementation | Vendor behind it |
|---|---|
| Arrow C++ (pyarrow) | Arrow ecosystem |
| Spark (writes through parquet-java, reads with its own vectorized reader) | Databricks |
| parquet-java on its own (under Hive, Flink and Iceberg's Java code) | Apache, everyone on the JVM |
| Trino (its own reader and writer) | Starburst |
| Velox (its own reader, reached through Presto C++) | IBM (watsonx.data runs Presto), Meta |
| DuckDB | MotherDuck |
| Polars | Polars Inc |
| arrow-rs (under DataFusion and delta-rs) | InfluxData, Delta users |
| ClickHouse (its own reader) | ClickHouse Inc |

The public report is organized by feature. Then the Spark, Velox and Trino
results open conversations with Databricks, IBM and Starburst. Version 2 adds
Confluent's writers (Tableflow and the S3 sink connector). IBM closed its
Confluent acquisition on 2026-03-17, so IBM and Confluent are one target.

## Goals

- A feature inventory generated from the Parquet format spec
  (`apache/parquet-format`, a pinned release tag): the enums in
  `parquet.thrift` (physical types, logical types, encodings, compression
  codecs, page types) plus the spec's documents for nested data, statistics,
  the page index, bloom filters and modular encryption. The generator is
  committed, so a new spec release regenerates the inventory.
- A set of cases. Each case says which values go into the file and which
  features it covers. We choose the values, so we know the right answer
  before any engine runs.
- Two grids:
  - **Reader grid:** a fixed set of files × every reader. This is where reader
    bugs show up.
  - **Writer grid:** each writer writes the case, and every reader reads the
    result. Only for cases the writer can produce.
- Filter checks: for statistics, the page index and bloom filters, each reader
  runs the case's filter and must return exactly the expected rows. A full
  scan that is right paired with a filtered read that is wrong is the most
  serious finding.
- One command reproduces any cell from a pinned commit.
- The method is public (in temper, `compat/parquet`). Results are private
  until each vendor has had at least a week to review its findings.

## Non-goals

- Confluent Tableflow and the S3 sink connector. Version 2.
- Closed engines (Snowflake, BigQuery, Databricks Photon, Athena). They need
  accounts and money.
- Performance. Behavior only.
- Table formats (Iceberg, Delta, Hudi). Schema evolution here means several
  Parquet files read as one dataset, not a table format's metadata.
- A site page design. The report format comes after the first results.

## Anti-goals

- pyarrow, or any engine, as the reference. A pyarrow bug would show up as six
  other engines failing. pyarrow is one implementation in the grid.
- A majority vote as the answer key. Five readers can share a bug.
- A fuzzer dump. Every case is a file a real user's pipeline could produce,
  and every finding is a value a user would get wrong.
- A finding a vendor can dismiss as "that's the binding, not our engine."
  Every engine runs the code its vendor ships, at a pinned version.
- Publishing a finding before the vendor has reviewed it.

## Constraints

- Everything runs locally in Docker on the user's machine (arm64), with every
  image pinned by digest.
- Version 1 uses only public open-source code, run on our own machines.
- Results go to the private results repository (`compat-results`, under
  `parquet/`), never to temper.
- Google technical writing style in every document and report. No temper
  jargon in prose.

## Approaches

| Approach | Gain | Cost | Decision |
|---|---|---|---|
| **A. One container per engine, a small adapter in each** | Each engine runs its vendor's real code at a pinned version. Findings hold up when a vendor pushes back. Same shape as `compat/postgres`. | About 9 adapters. Each must translate values into one canonical form. | **Chosen by the user.** |
| B. Python bindings only, one image | Faster to start. | pyvelox is thin and may not use Velox's Parquet reader the way Presto does. Trino still needs a server. A vendor can blame the binding. | Rejected. |
| C. Arrow's integration harness (archery) | Already exists. | It tests Arrow IPC between Arrow implementations, not Parquet across engines. | Rejected. |

## Design

### Answer key

1. **Values by construction.** Each case lists its values in canonical JSON
   (below). The expected result of reading the file is those values. The
   expected result of a filter is the rows of those values that satisfy it.
2. **The spec decides disagreements** that the values don't settle: for
   example, whether a reader must reject a file, or how a logical type must
   be interpreted. The case cites the spec section.
3. **Files from `apache/parquet-testing`** are used only where the repository
   documents their contents (in its README or a companion file). Its
   `bad_data/` files expect an error, and a reader that returns rows from one
   of them has a finding.

### Cases

One YAML file per case under `compat/parquet/cases/`:

```yaml
id: timestamp-nanos-utc
covers: [logical.TIMESTAMP, timestamp.unit/NANOS, timestamp.utc/true]
cite: "LogicalTypes.md#timestamp"
schema:                       # Parquet schema, written by the generator
  - {name: ts, physical: INT64, logical: {TIMESTAMP: {unit: NANOS, utc: true}}, repetition: OPTIONAL}
values:                       # canonical JSON, one object per row
  - {ts: {ts: "2262-04-11T23:47:16.854775807Z"}}
  - {ts: null}
filters:                      # optional; for statistics, page index, bloom filters
  - {where: "ts > '2000-01-01T00:00:00Z'", rows: [0]}
file:                         # how the reader-grid file is produced
  generator: pyarrow-lowlevel # or parquet-java-lowlevel, or parquet-testing:<path>
  options: {data_page_version: "2.0"}
```

The reader-grid file is produced once by the named generator and stored in
the private results with its checksum. The generator is itself an engine
under test (pyarrow or parquet-java), so a **file verifier** outside the grid
checks every file before its case is admitted: arrow-go (`apache/arrow-go`,
pinned), which is on the official status table and is not one of our
engines. The verifier reads the file, and also confirms the physical layout
the case asks for (encoding, page version, statistics fields). If the
verifier disagrees with the case's values, a person checks the bytes against
the spec before the case runs. A wrong file never reaches the grid.

The writer grid ignores `file:`. `schema` there is the logical intent (for
example "a UTC timestamp at nanosecond unit"). Each writer stores it with
whatever physical type it chooses for that logical type, and the report
records the choice. A writer that can't express the intent records
`refused`.

**Blaming the writer or the reader.** The verifier reads every writer-grid
file too. When the verifier and every reader that is otherwise right on this
case differ from the answer key in the same way, the writer is at fault, and
the finding goes in the writer's row once, not once per reader.

Version 1 starts with about 20 cases and grows to about 40, weighted toward
the groups most likely to give silent wrong answers: statistics and filters,
timestamps, decimals and nested nulls.

### Feature groups (inventory)

| Group | Members from |
|---|---|
| Physical and logical types | `Type`, `LogicalType`, `ConvertedType` in `parquet.thrift`; `LogicalTypes.md` |
| Timestamps | units (MILLIS, MICROS, NANOS), `isAdjustedToUTC`, INT96, dates outside the usual range |
| Decimals | INT32, INT64, FIXED_LEN_BYTE_ARRAY and BYTE_ARRAY storage; precision and scale limits |
| Nested data | lists, maps and structs; nulls at each level; empty vs null lists; legacy two-level lists |
| Encodings and compression | `Encoding` and `CompressionCodec` enums |
| Page format | data page v1 vs v2; dictionary pages; row groups and pages of uneven size |
| Statistics, page index, bloom filters | min/max (including the deprecated min/max fields and NaN), null counts, `ColumnIndex`/`OffsetIndex`, `BloomFilter.md` |
| Schema evolution across files | columns added, dropped, reordered or widened between files in one dataset |
| Modular encryption | `Encryption.md`: footer modes, column keys |
| Invalid files | `parquet-testing/bad_data` and truncated or inconsistent files a reader must reject |

### Engines and adapters

Each engine has an adapter with two commands, run inside its container:

- `read <file> [--where <filter>]` prints rows as canonical JSON, or an error
  object `{error, kind}` where `kind` is `refused` (the engine says the
  feature isn't supported) or `error`.
- `write <case.yml> <out.parquet>` writes the case's values with the engine's
  default settings, plus only the options the case names and the engine
  documents.

| Engine | Container | Reads with | Writes with |
|---|---|---|---|
| pyarrow | shared Python image | `pyarrow.parquet.read_table` | `write_table` |
| DuckDB | shared Python image | `read_parquet` | `COPY ... TO` |
| Polars | shared Python image | `pl.read_parquet` (native reader, never `use_pyarrow`) | `write_parquet` |
| arrow-rs | shared Python image | DataFusion's Python package (`datafusion`), which reads through arrow-rs | `COPY ... TO` |
| Spark | `apache/spark` with Python | `spark.read.parquet`, vectorized reader on (the default) | `df.write.parquet` with Spark's default timestamp type |
| parquet-java | JVM image with a small Java adapter | parquet-hadoop's example Group API | parquet-hadoop's example Group writer |
| Trino | `trinodb/trino`, Hive connector with a file metastore | external table over the file | `CREATE TABLE AS` into a Hive table |
| ClickHouse | `clickhouse/clickhouse-server` | `file('...', Parquet)` with shipped defaults | `INTO OUTFILE ... FORMAT Parquet` |
| Velox | `prestodb/presto-native` worker + `prestodb/presto` coordinator, Hive connector | external table over the file | not in version 1 |

Velox is a reader only in version 1. Its writer lives in
`velox/dwio/parquet/writer/arrow` and is a fork of Arrow C++'s writer, so it
would mostly repeat pyarrow. Trino and Presto need a declared table schema;
their adapters map the case schema to SQL types, and a case that can't be
mapped records `refused` with the reason.

Every adapter sets the session time zone to UTC.

### Canonical values

| Parquet value | Canonical JSON |
|---|---|
| integers | JSON number if within ±2^53, else `{"int": "<decimal string>"}` |
| floats | `{"f": "<shortest round-trip string>"}`, with `NaN`, `Infinity`, `-Infinity`, `-0.0` spelled out |
| decimals | `{"dec": "<string at the declared scale>"}` |
| strings | JSON string |
| binary | `{"b64": "..."}` |
| dates | `{"date": "YYYY-MM-DD"}`, proleptic Gregorian |
| timestamps | `{"ts": "<RFC 3339 at the declared unit>"}` with `Z` when adjusted to UTC, none when local |
| null | `null`, kept distinct from an empty list and from a struct whose fields are all null |
| lists, maps, structs | arrays, `{"map": [[k, v], ...]}` in file order, and objects |

### Outcomes

| Outcome | Meaning | Severity |
|---|---|---|
| Crash | The engine's process died. | 1 |
| Wrong rows under filter | The full scan matched, and the filtered read returned different rows. | 1 |
| Different value | The read succeeded and a value differs from the answer key. | 1 |
| Accepted invalid file | The reader returned rows from a file it must reject. | 2 |
| Different type | Same values, different type (for example a timestamp read back as a string). | 3 |
| Error | An error that doesn't say the feature is unsupported. | 3 |
| Refused | The engine says it doesn't support the feature. | 4 |
| Not claimed | The engine's own docs say it doesn't support the feature (cited in `subjects/<engine>/scope.yml`). Removed before scoring. | — |
| Match | Same values and type. | — |

A writer-grid cell whose writer refused the case is "not written", and its
readers aren't run.

### Results and reports

- Each check writes one JSON line to the private results repository:
  case, grid, writer, reader, outcome, the canonical diff and the engine
  version.
- A report, generated from those lines:
  - by feature group: one table per group, cases × engines;
  - by engine: crashes and silent wrong answers first, each with a one-command
    repro.
- Before anything is posted, every finding is reproduced on a fresh container
  from the pinned image.
- Posting follows the Postgres pattern: a Discussion (or issue where
  Discussions are off) per project, short, with the most serious findings
  only, then the full report after at least a week.

### Temper integration

Same shape as `compat/postgres`: `compat/parquet/temper.yml`, generated
lattices for the inventory, `compose.yml` with pinned images, an orchestrator
under `recipe/`, its tests, `make compat-parquet RESULTS=...` and
`make check-compat-parquet RESULTS=...`. The root `temper/features.yml` gets
the new subject features before their code.

### Build order

1. Inventory generator, case format, canonical values, the arrow-go file
   verifier, and the shared Python image (pyarrow, DuckDB, Polars,
   arrow-rs). First report on about 20 cases.
2. Spark and parquet-java.
3. Trino.
4. ClickHouse.
5. Velox through Presto C++.

Each step ends with a report run, and triage of its new findings before the
next engine.

## Left to the builder

- The parquet-format release tag to pin, and every image tag and digest.
- Whether `prestodb/presto-native` has an arm64 image. If not, run it under
  amd64 emulation and record that in the report.
- The low-level generators: how to set encodings, page versions and
  statistics fields exactly as a case asks.
- How each adapter converts its engine's types to canonical JSON, with tests
  that pin each conversion.
- How Trino and Presto discover a single file (external location per case
  directory is fine).

## Calls made without the user

- ClickHouse and standalone parquet-java added to the list (raised in the
  conversation, not objected to).
- Velox is a reader only in version 1 (its writer is a fork of Arrow's,
  verified in the Velox source tree).
- arrow-rs is reached through DataFusion's Python package, not a custom Rust
  program, because that is the code users run.
- Writers use default settings, because that is what users get.
- arrow-go is the file verifier, not a tested engine. It checks the
  generator's files and every writer's output before any reader's result
  counts.
- A case's schema is a logical intent in the writer grid. Each writer picks
  its own physical type, and the report records it.
- Version 1 starts with about 20 cases.
