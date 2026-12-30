import os
from journeys.runner_io import count_crashes, dbt_cmd


def test_counts_dropped_backends():
    log = (
        "Running with dbt=1.12.8\n"
        "server closed the connection unexpectedly\n"
        "server closed the connection unexpectedly\n"
        "Completed with 2 errors\n"
    )
    assert count_crashes(log) == 2


def test_counts_segfaults():
    log = "backend (pid 42) was terminated by signal 11: Segmentation fault\n"
    assert count_crashes(log) == 1


def test_clean_log_has_no_crashes():
    assert count_crashes("Completed successfully\n") == 0


def test_built_relations_reads_dbt_run_results():
    from journeys.runner_io import built_relations

    run_results = {"results": [
        {"unique_id": "model.jaffle_shop.customers", "status": "success",
         "relation_name": '"j_1"."public"."customers"'},
        {"unique_id": "seed.jaffle_shop.raw_orders", "status": "success",
         "relation_name": '"j_1"."public"."raw_orders"'},
        {"unique_id": "snapshot.jaffle_shop.orders_snapshot", "status": "success",
         "relation_name": '"j_1"."snapshots"."orders_snapshot"'},
        {"unique_id": "model.jaffle_shop.broken", "status": "error",
         "relation_name": '"j_1"."public"."broken"'},
        {"unique_id": "test.jaffle_shop.unique_customers", "status": "pass", "relation_name": None},
    ]}
    # Keyed by schema.table, without the per-run database name.
    assert built_relations(run_results) == {"public.customers", "public.raw_orders", "snapshots.orders_snapshot"}


def test_built_relations_falls_back_to_the_manifest_for_seeds():
    # dbt 1.12 writes relation_name: null for seeds; the manifest has the schema and alias.
    from journeys.runner_io import built_relations

    run_results = {"results": [{"unique_id": "seed.jaffle_shop.raw_orders", "status": "success",
                                "relation_name": None}]}
    manifest = {"nodes": {"seed.jaffle_shop.raw_orders": {"schema": "public", "alias": "raw_orders",
                                                           "name": "raw_orders"}}}
    assert built_relations(run_results, manifest) == {"public.raw_orders"}


def test_dbt_cmd_targets_the_project_profile():
    # a journey step's cmd is passed through, with the profiles dir pinned
    cmd = dbt_cmd(["dbt", "run"], profiles_dir="/p", project_dir="/j")
    assert cmd[:2] == ["dbt", "run"]
    assert "--profiles-dir" in cmd and "/p" in cmd
    assert "--project-dir" in cmd and "/j" in cmd


def test_canonical_key_names_a_model_independent_of_its_run_schema():
    from journeys.runner_io import canonical_key

    assert canonical_key("j_ab12.customers", "j_ab12") == "public.customers"
    assert canonical_key("j_ab12_elementary.dbt_models", "j_ab12") == "public_elementary.dbt_models"
    assert canonical_key("public.customers", "public") == "public.customers"
    assert canonical_key("other.t", "j_ab12") == "other.t"


def test_duckdb_profile_for_a_local_file_and_for_a_shared_service():
    import yaml
    from journeys.runner_io import profile_yaml

    local = yaml.safe_load(profile_yaml("jaffle_shop", "dbt-duckdb", path="/work/j_1.duckdb", schema="j_1", threads=4))
    out = local["jaffle_shop"]["outputs"]["subject"]
    assert (out["type"], out["path"], out["schema"], out["threads"]) == ("duckdb", "/work/j_1.duckdb", "j_1", 4)
    shared = yaml.safe_load(profile_yaml("jaffle_shop", "dbt-duckdb", path="hosted:db", schema="j_2", threads=4))
    assert shared["jaffle_shop"]["outputs"]["subject"]["path"] == "hosted:db"
    assert "token" not in profile_yaml("p", "dbt-duckdb", path="hosted:db", schema="s", threads=1)


def test_postgres_profile_is_unchanged():
    import yaml
    from journeys.runner_io import profile_yaml

    pg = yaml.safe_load(profile_yaml("jaffle_shop", "dbt-postgres", host="h", port=5433, user="u",
                                     password="", dbname="d", schema="public", threads=4))
    out = pg["jaffle_shop"]["outputs"]["subject"]
    assert (out["type"], out["host"], out["port"], out["dbname"]) == ("postgres", "h", 5433, "d")


def test_duckdb_types_map_to_the_comparison_types():
    from journeys.runner_io import duck_type

    assert duck_type("DECIMAL(16,2)") == "numeric"
    assert duck_type("DOUBLE") == "double precision"
    assert duck_type("INTEGER") == "int"
    assert duck_type("BIGINT") == "bigint"
    assert duck_type("VARCHAR") == "text"
    assert duck_type("TIMESTAMP") == "timestamp"
    assert duck_type("TIMESTAMP WITH TIME ZONE") == "timestamptz"
    assert duck_type("DATE") == "date"


def test_a_step_that_hangs_is_cut_off_and_says_so():
    from journeys.runner_io import run_with_timeout

    code, out, timed_out = run_with_timeout(["sh", "-c", "echo started; sleep 5"], timeout=0.5)
    assert timed_out and code != 0
    assert "started" in out  # the partial output is kept as evidence


def test_a_step_that_finishes_is_unchanged():
    from journeys.runner_io import run_with_timeout

    assert run_with_timeout(["sh", "-c", "echo ok; exit 3"], timeout=5) == (3, "ok\n", False)


def test_logs_never_carry_a_secret():
    from journeys.run import redact_text

    assert redact_text("connecting with S3CRET to hosted:db", ["S3CRET"]) == \
        "connecting with ***REDACTED*** to hosted:db"


def test_a_postgres_password_is_read_from_the_environment_never_written():
    import yaml
    from journeys.runner_io import profile_yaml

    text = profile_yaml("p", "dbt-postgres", threads=4, host="h", port=5432, user="u", password="",
                        password_env="HOSTED_TOKEN", dbname="db", schema="j_1", sslmode="verify-full",
                        sslrootcert="system")
    out = yaml.safe_load(text)["p"]["outputs"]["subject"]
    assert out["password"] == "{{ env_var('HOSTED_TOKEN') }}"
    assert (out["sslmode"], out["sslrootcert"]) == ("verify-full", "system")


def _io(subject):
    from journeys.runner_io import LocalRunnerIO

    return LocalRunnerIO(subject, subject, project_dir="/p", profiles_dir="/r", log_dir="/l")


def test_a_shared_postgres_database_gets_a_fresh_schema_not_a_database():
    from journeys.subjects import Subject

    s = Subject(id="hosted.pg", adapter="dbt-postgres", label="x",
                connect={"via": "hosted", "host": "h", "dbname": "db", "shared": True, "secret_env": "HOSTED_TOKEN"})
    loc = _io(s)._loc(s, "j_1")
    assert (loc["dbname"], loc["schema"], loc["shared"]) == ("db", "j_1", True)


def test_a_postgres_service_gets_a_fresh_database_per_run():
    from journeys.subjects import Subject

    s = Subject(id="pg", adapter="dbt-postgres", label="x", connect={"via": "compose", "service": "pg"})
    loc = _io(s)._loc(s, "j_1")
    assert (loc["dbname"], loc["schema"], loc["shared"]) == ("j_1", "public", False)


def test_a_shared_duckdb_service_uses_the_subjects_path():
    from journeys.subjects import Subject

    s = Subject(id="hosted", adapter="dbt-duckdb", label="x",
                connect={"via": "duckdb", "path": "hosted:db", "shared": True})
    loc = _io(s)._loc(s, "j_1")
    assert (loc["path"], loc["schema"], loc["shared"]) == ("hosted:db", "j_1", True)


def test_stop_errors_reads_dbt_error_messages_from_a_log():
    from journeys.runner_io import stop_errors
    log = "\n".join([
        "\x1b[0m13:09:55  2 of 5 ERROR creating sql view model public.stg_orders ... [\x1b[31mERROR\x1b[0m in 0.17s]",
        "\x1b[0m13:09:55    Database Error in model stg_orders (models/staging/stg_orders.sql)",
        "  Restart read required",
        "\x1b[0m13:09:55    Database Error in model stg_payments (models/staging/stg_payments.sql)",
        "  Restart read required",
        "  Database Error in model customers (models/customers.sql)",
        "  The catalog snapshot used for this transaction has been invalidated. Received from PG: 11, expected >= 13",
        "  Database Error in model orders (models/orders.sql)",
        "  [Query error (yb/tserver/service_util.h:382): The catalog snapshot used ...]",
        "  Runtime Error in model x (models/x.sql)",
        "  server closed the connection unexpectedly",
    ])
    # one entry per distinct message, in order; detail after the first sentence
    # and bracketed wrapper lines are dropped
    assert stop_errors(log) == [
        "Restart read required",
        "The catalog snapshot used for this transaction has been invalidated",
        "server closed the connection unexpectedly",
    ]


def test_stop_errors_is_empty_for_a_clean_log():
    from journeys.runner_io import stop_errors
    assert stop_errors("Done. PASS=5 WARN=0 ERROR=0 SKIP=0 TOTAL=5") == []


def test_the_crash_signal_definition_names_every_counted_marker():
    from journeys.runner_io import CRASH_MARKERS, crash_signal_definition
    text = crash_signal_definition()
    assert text.startswith("Crash signals are lines in dbt's output that say")
    for m in CRASH_MARKERS:
        assert f"“{m.pattern}”" in text


def test_dbt_cmd_runs_the_subjects_dbt():
    cmd = dbt_cmd(["dbt", "run", "--select", "x"], profiles_dir="/p", project_dir="/j", dbt_bin="/opt/dbt2/bin/dbt")
    assert cmd[:4] == ["/opt/dbt2/bin/dbt", "run", "--select", "x"]
    assert dbt_cmd(["dbt", "run"], profiles_dir="/p", project_dir="/j")[0] == "dbt"


def test_redshift_profile_reads_the_password_from_the_environment():
    import yaml
    from journeys.runner_io import profile_yaml
    rs = yaml.safe_load(profile_yaml("jaffle_shop", "dbt-redshift", host="h.example", port=5439, user="admin",
                                     password="secret", password_env="REDSHIFT_PASSWORD", dbname="temper_dbt",
                                     schema="j_1", threads=4))
    out = rs["jaffle_shop"]["outputs"]["subject"]
    assert out == {"type": "redshift", "host": "h.example", "port": 5439, "user": "admin",
                   "password": "{{ env_var('REDSHIFT_PASSWORD') }}", "dbname": "temper_dbt", "schema": "j_1",
                   "threads": 4}


def test_a_hosted_subject_can_read_its_host_from_the_environment(monkeypatch):
    from journeys.runner_io import _cp
    from journeys.subjects import Subject
    monkeypatch.setenv("RS_HOST", "wg.example.com")
    s = Subject(id="rs", adapter="dbt-redshift", label="rs",
                connect={"via": "hosted", "host_env": "RS_HOST", "port": 5439, "user": "admin", "dbname": "d"})
    assert (_cp(s)["host"], _cp(s)["port"]) == ("wg.example.com", 5439)


def test_teardown_sql_avoids_functions_redshift_lacks():
    import inspect
    from journeys.runner_io import LocalRunnerIO
    src = inspect.getsource(LocalRunnerIO._drop_schemas)
    pg_part = src[src.rindex("with _conn("):]  # the Postgres-protocol query (Redshift), not DuckDB's
    assert "starts_with(schema_name" not in pg_part  # Redshift has no starts_with(); left() works on both
    assert "left(schema_name" in pg_part


def test_teardown_drops_the_reference_builds_schemas_on_a_shared_database(tmp_path):
    """A shared answer key (one database for every run) must not keep a ref_ schema per cell."""
    import duckdb
    from journeys.runner_io import LocalRunnerIO
    from journeys.subjects import Subject
    db = str(tmp_path / "shared.duckdb")
    con = duckdb.connect(db)
    for s in ("ref_abc", "ref_abc_elementary", "ref_abcd", "keep_me"):
        con.execute(f'CREATE SCHEMA "{s}"')
    con.close()
    ref = Subject(id="shared", adapter="dbt-duckdb", label="s", connect={"via": "duckdb", "path": db, "shared": True})
    io = LocalRunnerIO(ref, ref, project_dir=str(tmp_path), profiles_dir=str(tmp_path), log_dir=str(tmp_path))
    io._ref_db = "ref_abc"
    io.teardown()
    con = duckdb.connect(db)
    left = {r[0] for r in con.execute("select schema_name from information_schema.schemata "
                                      "where catalog_name = current_database()").fetchall()}
    con.close()
    assert "ref_abc" not in left and "ref_abc_elementary" not in left
    assert {"ref_abcd", "keep_me"} <= left  # only this cell's reference schemas go


def test_a_non_dbt_step_runs_as_written():
    assert dbt_cmd(["dbt-autofix", "deprecations"], profiles_dir="/p", project_dir="/j") == ["dbt-autofix", "deprecations"]


def test_every_run_starts_from_a_pristine_copy_of_the_project(tmp_path):
    """A step may edit the project (dbt-autofix does); the next run must not see the edit."""
    from journeys.runner_io import LocalRunnerIO
    from journeys.subjects import Subject
    src = tmp_path / "proj"
    src.mkdir()
    (src / "dbt_project.yml").write_text("name: p\nprofile: p\n")
    duck = Subject(id="duckdb.local", adapter="dbt-duckdb", label="d", connect={"via": "file"})
    io = LocalRunnerIO(duck, duck, project_dir=str(src), profiles_dir=str(tmp_path / "prof"),
                       log_dir=str(tmp_path / "logs"), work_dir=str(tmp_path / "work"))
    io.fresh(duck)
    first = io.project_dir
    assert first != str(src)
    with open(os.path.join(first, "dbt_project.yml"), "a") as fh:
        fh.write("edited: true\n")
    io.fresh(duck)
    assert io.project_dir != first
    assert "edited" not in open(os.path.join(io.project_dir, "dbt_project.yml")).read()
    assert "edited" not in (src / "dbt_project.yml").read_text()


def test_a_hosted_database_per_run_is_dropped_after_the_run_and_the_cell(monkeypatch, tmp_path):
    """A project that writes to a fixed schema (jaffle-shop's raw) needs its own database
    per run; on a hosted service that database must not outlive the run."""
    import contextlib
    from journeys import runner_io
    from journeys.runner_io import LocalRunnerIO
    from journeys.subjects import Subject
    sql = []

    class Conn:
        def execute(self, q, *a):
            sql.append(q)

    monkeypatch.setattr(runner_io, "_conn", lambda cp, db: contextlib.nullcontext(Conn()))
    rs = Subject(id="rs", adapter="dbt-redshift", label="rs", teardown={"drop_database": True},
                 connect={"via": "hosted", "host": "h", "port": 5439, "user": "admin", "dbname": "temper_dbt"})
    io = LocalRunnerIO(rs, rs, project_dir=str(tmp_path), profiles_dir=str(tmp_path), log_dir=str(tmp_path))
    io._db, io._ref_db = "j_1", "ref_1"
    io.end_run(rs)
    io.teardown()
    assert sql == ['DROP DATABASE "j_1"', 'DROP DATABASE "ref_1"']


def test_stop_errors_reads_dbt_v2_errors_too():
    from journeys.runner_io import stop_errors
    log = "\n".join([
        "=================== Errors and Warnings ====================",
        "\x1b[33m[warning]\x1b[0m [SemanticModelDeprecated (dbt1157)]: The package uses legacy YAML. Please migrate.",
        "[error] [SerializationError (dbt1013)]: Invalid model definition `jaffle_shop.materialized`: Unrecognized key `jaffle_shop.materialized`. Custom keys must go under `+meta`.",
        "  --> ../projects/jaffle-shop-classic/dbt_project.yml:24:21",
        "[error] [DbtYamlValidationError (dbt1159)]: Deprecated test arguments: [\"values\"] at top-level detected. Please migrate to the new format.",
        "[error] [DbtYamlValidationError (dbt1159)]: Deprecated test arguments: [\"values\"] at top-level detected. Please migrate to the new format.",
        "Finished 'seed' with 3 errors for target 'subject' [232ms]",
    ])
    # errors only (not warnings), first sentence, each distinct message once
    assert stop_errors(log) == [
        "Invalid model definition `jaffle_shop.materialized`: Unrecognized key `jaffle_shop.materialized`",
        'Deprecated test arguments: ["values"] at top-level detected',
    ]


def test_the_lock_file_records_which_package_versions_dbt_deps_resolved():
    from journeys.runner_io import parse_package_lock
    lock = """packages:
  - package: dbt-labs/dbt_utils
    version: 1.3.3
  - git: https://github.com/dbt-labs/dbt-audit-helper.git
    revision: 6c2bb2b8b8e3a3c6c9d0f1e2a3b4c5d6e7f8a9b0
sha1_hash: abc
"""
    assert parse_package_lock(lock) == [
        "dbt-labs/dbt_utils 1.3.3",
        "https://github.com/dbt-labs/dbt-audit-helper.git @ 6c2bb2b8b8e3a3c6c9d0f1e2a3b4c5d6e7f8a9b0",
    ]
    assert parse_package_lock("") == []


def test_a_hosted_database_can_be_force_dropped(monkeypatch, tmp_path):
    """A session a tool left open (seen on Redshift after an Elementary cell) must not keep
    a run's database alive: teardown drop_database: force ends such sessions."""
    import contextlib
    from journeys import runner_io
    from journeys.runner_io import LocalRunnerIO
    from journeys.subjects import Subject
    sql = []

    class Conn:
        def execute(self, q, *a):
            sql.append(q)

    monkeypatch.setattr(runner_io, "_conn", lambda cp, db: contextlib.nullcontext(Conn()))
    rs = Subject(id="rs", adapter="dbt-redshift", label="rs", teardown={"drop_database": "force"},
                 connect={"via": "hosted", "host": "h", "port": 5439, "user": "admin", "dbname": "temper_dbt"})
    io = LocalRunnerIO(rs, rs, project_dir=str(tmp_path), profiles_dir=str(tmp_path), log_dir=str(tmp_path))
    io._db, io._ref_db = "j_1", "ref_1"
    io.end_run(rs)
    io.teardown()
    assert sql == ['DROP DATABASE "j_1" FORCE', 'DROP DATABASE "ref_1" FORCE']


def test_stop_errors_name_this_runs_database_not_its_generated_id():
    # Each run gets its own database (j_<8 hex>, ref_<8 hex> for the reference),
    # so the same error would read as a different one in every run, and the id
    # looks like a fault in the setup rather than a message from dbt.
    from journeys.runner_io import stop_errors
    log = '[error] [DbDriverFailed (dbt1308)]: [redshift] Could not prepare statement: ERROR: "j_502d960d" does not exist (SQLSTATE 3D000)'
    assert stop_errors(log) == [
        "[redshift] Could not prepare statement: ERROR: \"<this run's database>\" does not exist (SQLSTATE 3D000)"]
    assert stop_errors('[error] [X]: "ref_0a1b2c3d" does not exist') == ['"<this run\'s database>" does not exist']
    assert stop_errors('[error] [X]: "temper_dbt" does not exist') == ['"temper_dbt" does not exist']


def test_seeded_tables_reads_dbt_v1_and_v2_seed_logs():
    from journeys.runner_io import seeded_tables
    v1 = "\n".join([
        "\x1b[0m22:12:12  1 of 3 START seed file public.raw_customers .......... [RUN]",
        "\x1b[0m22:12:13  3 of 3 OK loaded seed file public.raw_payments ........ [\x1b[32mINSERT 113\x1b[0m in 1.13s]",
        "\x1b[0m22:12:13  1 of 3 OK loaded seed file public.raw_customers ....... [\x1b[32mINSERT 100\x1b[0m in 1.32s]",
    ])
    v2 = "\n".join([
        " Succeeded seed  raw.raw_products (table) [3 of 6 in 1.21s]",
        " Succeeded seed  raw.raw_items (table) [5 of 6 in 2m17s]",
        "Processed: 6 seeds",
    ])
    assert seeded_tables(v1) == ["public.raw_customers", "public.raw_payments"]
    assert seeded_tables(v2) == ["raw.raw_items", "raw.raw_products"]
    assert seeded_tables("Found 5 models, 3 seeds") == []


def test_failed_nodes_reads_what_failed_inside_a_step():
    from journeys.runner_io import failed_nodes
    v2 = "\n".join([
        " Succeeded seed  public.raw_customers (table) [3 of 3 in 1.28s]",
        "   Failed [  1.23s] hook  elementary-on-run-end-0",
        "Summary: 5 total | 4 success | 1 error",
    ])
    v1 = "\x1b[0m13:09:55  2 of 5 ERROR creating sql view model public.stg_orders ... [\x1b[31mERROR\x1b[0m in 0.17s]"
    assert failed_nodes(v2) == ["hook elementary-on-run-end-0"]
    assert failed_nodes(v1) == ["model public.stg_orders"]
    assert failed_nodes("Done. PASS=5 ERROR=0") == []


# -- ClickHouse (dbt-clickhouse) ----------------------------------------------
import pytest


def test_clickhouse_profile_uses_http_and_the_run_database_as_schema():
    import yaml
    from journeys.runner_io import profile_yaml
    out = yaml.safe_load(profile_yaml("jaffle_shop", "dbt-clickhouse", 4, host="clickhouse_local", port=8123,
                                      user="default", password="", password_env=None, schema="j_1"))
    assert out["jaffle_shop"]["outputs"]["subject"] == {
        "type": "clickhouse", "host": "clickhouse_local", "port": 8123, "user": "default", "password": "",
        "schema": "j_1", "secure": False, "threads": 4}


def test_clickhouse_profile_reads_the_password_from_the_environment():
    import yaml
    from journeys.runner_io import profile_yaml
    out = yaml.safe_load(profile_yaml("p", "dbt-clickhouse", 1, host="h", port=8123, user="u", password="x",
                                      password_env="CLICKHOUSE_PASSWORD", schema="j_1"))
    assert out["p"]["outputs"]["subject"]["password"] == "{{ env_var('CLICKHOUSE_PASSWORD') }}"


@pytest.mark.parametrize("ch,want", [
    ("Int32", "int"), ("Int64", "bigint"), ("Int16", "smallint"), ("UInt8", "smallint"), ("UInt64", "bigint"),
    ("Float32", "real"), ("Float64", "double precision"), ("Decimal(18, 2)", "numeric"), ("String", "text"),
    ("FixedString(3)", "text"), ("Date", "date"), ("Date32", "date"), ("DateTime", "timestamp"),
    ("DateTime64(6)", "timestamp"), ("DateTime64(6, 'UTC')", "timestamptz"), ("DateTime('UTC')", "timestamptz"),
    ("Bool", "boolean"), ("Nullable(Int32)", "int"), ("LowCardinality(String)", "text"),
    ("LowCardinality(Nullable(String))", "text"), ("UUID", "uuid")])
def test_clickhouse_types_as_the_comparison_names_them(ch, want):
    from journeys.runner_io import ch_type
    assert ch_type(ch) == want


def test_built_relations_reads_clickhouse_backticks():
    from journeys.runner_io import built_relations
    rr = {"results": [{"unique_id": "model.j.customers", "status": "success",
                       "relation_name": "`j_1`.`customers`"}]}
    assert built_relations(rr) == {"j_1.customers"}


def test_a_clickhouse_run_gets_its_own_database_named_like_the_run():
    from journeys.runner_io import LocalRunnerIO
    from journeys.subjects import Subject
    s = Subject(id="ch", adapter="dbt-clickhouse", label="ch", connect={"via": "compose", "service": "clickhouse_local"})
    io = LocalRunnerIO(s, s, project_dir="/p", profiles_dir="/r", log_dir="/l")
    loc = io._loc(s, "j_1")
    assert (loc["kind"], loc["schema"], loc["shared"], loc["cp"]["host"], loc["cp"]["port"]) == \
        ("ch", "j_1", True, "clickhouse_local", 8123)


def test_a_clickhouse_password_comes_from_its_secret_env(monkeypatch):
    from journeys.runner_io import _ch_cp
    from journeys.subjects import Subject
    monkeypatch.setenv("CH_PW", "s3cret")
    s = Subject(id="ch", adapter="dbt-clickhouse", label="ch",
                connect={"via": "compose", "service": "clickhouse_local", "secret_env": "CH_PW"})
    assert (_ch_cp(s)["password"], _ch_cp(s)["password_env"]) == ("s3cret", "CH_PW")



def test_a_hosted_clickhouse_connects_over_tls():
    # ClickHouse Cloud serves HTTPS on 8443; the host comes from the environment.
    import yaml
    from journeys.runner_io import profile_yaml
    out = yaml.safe_load(profile_yaml("p", "dbt-clickhouse", 1, host="h", port=8443, user="default", password="",
                                      password_env="CH_PW", schema="j_1", secure=True))
    assert (out["p"]["outputs"]["subject"]["port"], out["p"]["outputs"]["subject"]["secure"]) == (8443, True)


def test_a_hosted_clickhouse_subject_reads_secure_and_its_host_from_the_environment(monkeypatch):
    from journeys.runner_io import _ch_cp
    from journeys.subjects import Subject
    monkeypatch.setenv("CH_HOST", "abc.example.cloud")
    s = Subject(id="cloud", adapter="dbt-clickhouse", label="cloud",
                connect={"via": "hosted", "host_env": "CH_HOST", "port": 8443, "secure": True, "secret_env": "CH_PW"})
    cp = _ch_cp(s)
    assert (cp["host"], cp["port"], cp["secure"]) == ("abc.example.cloud", 8443, True)
    local = Subject(id="ch", adapter="dbt-clickhouse", label="ch", connect={"via": "compose", "service": "clickhouse_local"})
    assert _ch_cp(local)["secure"] is False


def test_the_clickhouse_client_uses_tls_when_the_subject_does(monkeypatch):
    import sys
    import types
    from journeys.runner_io import _ch_client
    seen = {}
    monkeypatch.setitem(sys.modules, "clickhouse_connect",
                        types.SimpleNamespace(get_client=lambda **kw: seen.update(kw) or "client"))
    _ch_client({"host": "h", "port": 8443, "user": "default", "password": "p", "secure": True})
    assert (seen["port"], seen["secure"]) == (8443, True)


def test_a_hosted_clickhouse_run_writes_a_tls_profile(tmp_path, monkeypatch):
    import yaml
    from journeys.runner_io import LocalRunnerIO
    from journeys.subjects import Subject
    monkeypatch.setenv("CH_HOST", "abc.example.cloud")
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "dbt_project.yml").write_text("profile: jaffle_shop\n")
    s = Subject(id="cloud", adapter="dbt-clickhouse", label="cloud",
                connect={"via": "hosted", "host_env": "CH_HOST", "port": 8443, "secure": True, "secret_env": "CH_PW"})
    io = LocalRunnerIO(s, s, project_dir=str(tmp_path / "p"), profiles_dir=str(tmp_path / "r"), log_dir=str(tmp_path / "l"))
    (tmp_path / "r").mkdir()
    io._start(s, "j_1")
    out = yaml.safe_load((tmp_path / "r" / "profiles.yml").read_text())["jaffle_shop"]["outputs"]["subject"]
    assert (out["host"], out["port"], out["secure"], out["password"]) == \
        ("abc.example.cloud", 8443, True, "{{ env_var('CH_PW') }}")


def test_dbt2_runs_with_the_drivers_the_image_downloaded(tmp_path):
    from journeys.runner_io import dbt2_env

    (tmp_path / "drivers").mkdir()
    env = dbt2_env({"HOME": "/tmp/home", "PATH": "/bin"}, str(tmp_path / "drivers"))
    # Read-only in the image: dbt v2 uses a cached driver it can't replace, and
    # tries to refresh one it can, which fails on a network with no internet.
    assert env == {"HOME": "/tmp/home", "PATH": "/bin", "XDG_CACHE_HOME": str(tmp_path / "drivers")}


def test_each_dbt_v2_binary_has_its_own_drivers():
    # A dbt v2 build downloads the drivers it was released with: 2.0.x gets
    # adbc_clickhouse 0.1.1, the 2.1 beta 0.1.2. The image keeps them apart.
    from journeys.runner_io import drivers_for

    assert drivers_for("/opt/dbt2/bin/dbt") == "/opt/dbt2-drivers"
    assert drivers_for("/opt/dbt21/bin/dbt") == "/opt/dbt21-drivers"


def test_a_step_runs_with_its_binarys_drivers(tmp_path, monkeypatch):
    from journeys import runner_io
    from journeys.runner_io import LocalRunnerIO
    from journeys.subjects import Subject
    from journeys.load import _step

    seen = {}
    monkeypatch.setattr(runner_io, "run_with_timeout",
                        lambda cmd, timeout, cwd=None, env=None: seen.update(cmd=cmd, env=env) or (0, "", False))
    monkeypatch.setattr(runner_io, "dbt2_env", lambda env, drivers: {"XDG_CACHE_HOME": drivers})
    s = Subject(id="ch", adapter="dbt-clickhouse", label="ch", dbt_bin="/opt/dbt21/bin/dbt",
                connect={"via": "compose", "service": "clickhouse_local"})
    io = LocalRunnerIO(s, s, project_dir=str(tmp_path), profiles_dir=str(tmp_path), log_dir=str(tmp_path))
    io._db = io._ref_db = "j_1"
    io.exec_step(s, _step("connect", {"cmd": ["dbt", "debug"], "quote": "$ dbt debug",
                                      "source": "https://example/#s", "read": "2026-12-09"}), 0)
    assert (seen["cmd"][0], seen["env"]) == ("/opt/dbt21/bin/dbt", {"XDG_CACHE_HOME": "/opt/dbt21-drivers"})


def test_without_downloaded_drivers_dbt2_keeps_its_environment(tmp_path):
    from journeys.runner_io import dbt2_env

    env = {"HOME": "/tmp/home"}
    assert dbt2_env(env, str(tmp_path / "missing")) == env


# -- Snowflake ---------------------------------------------------------------

SF_CONNECT = {"via": "hosted", "host_env": "SNOWFLAKE_ACCOUNT", "secret_env": "SNOWFLAKE_PASSWORD",
              "user": "TEMPER_SVC", "role": "TEMPER_ROLE", "warehouse": "TEMPER_WH"}


def _sf_subject(**kw):
    from journeys.subjects import Subject
    return Subject(id="snowflake", adapter="dbt-snowflake", label="snowflake", connect=dict(SF_CONNECT), **kw)


class _SfFake:
    """Stands in for a snowflake-connector connection: records each statement."""

    def __init__(self, sql, rows=None):
        self.sql, self.rows = sql, rows or []

    def cursor(self):
        return self

    def execute(self, q, *a):
        self.sql.append(q)
        return self

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_snowflake_profile_names_the_account_and_token_by_environment_variable():
    import yaml
    from journeys.runner_io import profile_yaml
    p = yaml.safe_load(profile_yaml("jaffle_shop", "dbt-snowflake", threads=4, account="acme-x1",
                                    account_env="SNOWFLAKE_ACCOUNT", user="TEMPER_SVC", role="TEMPER_ROLE",
                                    warehouse="TEMPER_WH", password="tok", password_env="SNOWFLAKE_PASSWORD",
                                    database="J_1", schema="PUBLIC"))
    assert p["jaffle_shop"]["outputs"]["subject"] == {
        "type": "snowflake", "account": "{{ env_var('SNOWFLAKE_ACCOUNT') }}", "user": "TEMPER_SVC",
        "password": "{{ env_var('SNOWFLAKE_PASSWORD') }}", "role": "TEMPER_ROLE", "warehouse": "TEMPER_WH",
        "database": "J_1", "schema": "PUBLIC", "threads": 4}


def test_a_snowflake_subject_reads_its_account_and_token_from_the_environment(monkeypatch):
    from journeys.runner_io import _sf_cp
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "acme-x1")
    monkeypatch.setenv("SNOWFLAKE_PASSWORD", "tok")
    cp = _sf_cp(_sf_subject())
    assert (cp["account"], cp["password"], cp["user"], cp["role"], cp["warehouse"]) == \
        ("acme-x1", "tok", "TEMPER_SVC", "TEMPER_ROLE", "TEMPER_WH")
    assert (cp["account_env"], cp["password_env"]) == ("SNOWFLAKE_ACCOUNT", "SNOWFLAKE_PASSWORD")


def test_a_snowflake_run_creates_its_own_database_and_writes_a_profile(monkeypatch, tmp_path):
    from journeys import runner_io
    from journeys.runner_io import LocalRunnerIO
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "acme-x1")
    monkeypatch.setenv("SNOWFLAKE_PASSWORD", "tok")
    sql = []
    monkeypatch.setattr(runner_io, "_sf_conn", lambda cp, database=None: _SfFake(sql))
    (tmp_path / "dbt_project.yml").write_text("name: p\nprofile: p\n")
    sf = _sf_subject()
    io = LocalRunnerIO(sf, sf, project_dir=str(tmp_path), profiles_dir=str(tmp_path / "prof"), log_dir=str(tmp_path))
    io._start(sf, "j_1")
    assert sql == ['CREATE DATABASE "J_1"']
    text = (tmp_path / "prof" / "profiles.yml").read_text()
    import yaml
    out = yaml.safe_load(text)["p"]["outputs"]["subject"]
    assert (out["type"], out["database"], out["schema"]) == ("snowflake", "J_1", "PUBLIC")
    assert "acme-x1" not in text and "tok" not in text


def test_snowflake_relations_name_the_same_table_in_any_case():
    """dbt v1 names J_1.PUBLIC.CUSTOMERS and dbt v2 may name "j_1"."public"."customers": one table."""
    from journeys.runner_io import canonical_key
    assert canonical_key("PUBLIC.CUSTOMERS", "PUBLIC", fold_case=True) == "public.customers"
    assert canonical_key("public.customers", "PUBLIC", fold_case=True) == "public.customers"
    assert canonical_key("PUBLIC_ELEMENTARY.DBT_MODELS", "PUBLIC", fold_case=True) == "public_elementary.dbt_models"


def test_other_warehouses_keep_their_relation_case():
    from journeys.runner_io import canonical_key
    assert canonical_key("j_1.Customers", "j_1") == "public.Customers"


@pytest.mark.parametrize("name,scale,want", [
    ("FIXED", 0, "bigint"), ("FIXED", 2, "numeric"), ("REAL", None, "double precision"), ("TEXT", None, "text"),
    ("DATE", None, "date"), ("TIMESTAMP_NTZ", None, "timestamp"), ("TIMESTAMP_LTZ", None, "timestamptz"),
    ("TIMESTAMP_TZ", None, "timestamptz"), ("BOOLEAN", None, "boolean"), ("TIME", None, "time"),
    ("VARIANT", None, "variant")])
def test_snowflake_types_as_the_comparison_names_them(name, scale, want):
    from journeys.runner_io import sf_type
    assert sf_type(name, scale) == want


def test_a_snowflake_database_per_run_is_dropped_after_the_run_and_the_cell(monkeypatch, tmp_path):
    """A stopped run and the reference build both leave a database on a hosted account: drop each."""
    from journeys import runner_io
    from journeys.runner_io import LocalRunnerIO
    sql = []
    monkeypatch.setattr(runner_io, "_sf_conn", lambda cp, database=None: _SfFake(sql))
    sf = _sf_subject(teardown={"drop_database": True})
    io = LocalRunnerIO(sf, sf, project_dir=str(tmp_path), profiles_dir=str(tmp_path), log_dir=str(tmp_path))
    io._db, io._ref_db = "j_1", "ref_1"
    io.end_run(sf)
    io.teardown()
    assert sql == ['DROP DATABASE IF EXISTS "J_1"', 'DROP DATABASE IF EXISTS "REF_1"']


def test_a_snowflake_run_records_snowflakes_version(monkeypatch, tmp_path):
    from journeys import runner_io
    from journeys.runner_io import LocalRunnerIO
    monkeypatch.setattr(runner_io, "_sf_conn", lambda cp, database=None: _SfFake([], rows=[("10.44.101",)]))
    sf = _sf_subject()
    io = LocalRunnerIO(sf, sf, project_dir=str(tmp_path), profiles_dir=str(tmp_path), log_dir=str(tmp_path))
    io._db = "j_1"
    assert io._version(sf) == "Snowflake 10.44.101"


@pytest.mark.parametrize("output,want", [
    ("dbt 2.0.18\n", "dbt 2.0.18"),
    ("\x1b[0m20:35:17  dbt v2 is available.\nCore:\n  - installed: 1.12.8\n  - latest:    1.12.8\n", "dbt-core 1.12.8"),
    ("something else\n", None)])
def test_dbt_version_reads_dbt_v1_and_v2_version_output(output, want):
    from journeys.runner_io import dbt_version
    assert dbt_version(output) == want


class _SfTableFake(_SfFake):
    """A connection that finds one table in INFORMATION_SCHEMA (or none) and returns its rows."""

    def __init__(self, sql, found, description=(), rows=()):
        super().__init__(sql)
        self.found, self.description, self.result = found, list(description), list(rows)
        self.params = []

    def execute(self, q, params=None):
        self.sql.append(q)
        self.params.append(params)
        return self

    def fetchone(self):
        return self.found

    def fetchall(self):
        return self.result


def _sf_io(monkeypatch, tmp_path, fake):
    from journeys import runner_io
    from journeys.runner_io import LocalRunnerIO
    monkeypatch.setattr(runner_io, "_sf_conn", lambda cp, database=None: fake)
    monkeypatch.setattr(runner_io, "_sf_type_name", lambda code: {0: "FIXED", 2: "TEXT"}[code])
    sf = _sf_subject()
    return sf, LocalRunnerIO(sf, sf, project_dir=str(tmp_path), profiles_dir=str(tmp_path), log_dir=str(tmp_path))


def test_a_snowflake_table_is_read_by_its_exact_name_whatever_case_dbt_used(monkeypatch, tmp_path):
    from collections import namedtuple
    Col = namedtuple("Col", "name type_code scale")
    fake = _SfTableFake([], ("PUBLIC", "CUSTOMERS"), [Col("ID", 0, 0), Col("NAME", 2, None)], [(1, "a")])
    sf, io = _sf_io(monkeypatch, tmp_path, fake)
    t = io._table(sf, "j_1", "public.customers")
    assert fake.params[0] == ("PUBLIC", "CUSTOMERS")
    assert fake.sql[-1] == 'SELECT * FROM "PUBLIC"."CUSTOMERS"'
    assert (t.columns, t.types, t.rows) == (["ID", "NAME"], {"ID": "bigint", "NAME": "text"}, [{"ID": "1", "NAME": "a"}])


def test_a_snowflake_table_that_isnt_there_says_so(monkeypatch, tmp_path):
    sf, io = _sf_io(monkeypatch, tmp_path, _SfTableFake([], None))
    with pytest.raises(LookupError):
        io._table(sf, "j_1", "public.missing")


def test_a_snowflake_run_keys_built_tables_without_regard_to_case(monkeypatch, tmp_path):
    """dbt v1 reports J_1.PUBLIC.CUSTOMERS and dbt v2 may report "j_1"."public"."orders": both key in lower case."""
    import json as _json
    sf, io = _sf_io(monkeypatch, tmp_path, _SfTableFake([], None))
    (tmp_path / "target").mkdir()
    (tmp_path / "target" / "run_results.json").write_text(_json.dumps({"results": [
        {"unique_id": "model.p.customers", "status": "success", "relation_name": "J_1.PUBLIC.CUSTOMERS"},
        {"unique_id": "model.p.orders", "status": "success", "relation_name": '"j_1"."public"."orders"'}]}))
    io._db = "j_1"
    built = {}
    io._record_built(built, "PUBLIC")
    assert built == {"public.customers": "PUBLIC.CUSTOMERS", "public.orders": "public.orders"}


# -- subject.trino_local and subject.spark_local ---------------------------------
import pytest
import yaml


def test_trino_profile_names_the_catalog_and_schema():
    from journeys.runner_io import profile_yaml

    y = yaml.safe_load(profile_yaml("p", "dbt-trino", 4, host="trino_local", port=8080, user="temper",
                                    catalog="lake", schema="j_1"))
    assert y["p"]["outputs"]["subject"] == {"type": "trino", "method": "none", "host": "trino_local", "port": 8080,
                                            "http_scheme": "http", "user": "temper", "database": "lake",
                                            "schema": "j_1", "threads": 4}


def test_spark_profile_uses_thrift():
    from journeys.runner_io import profile_yaml

    y = yaml.safe_load(profile_yaml("p", "dbt-spark", 4, host="spark_local", port=10000, schema="j_1"))
    assert y["p"]["outputs"]["subject"] == {"type": "spark", "method": "thrift", "host": "spark_local",
                                            "port": 10000, "schema": "j_1", "threads": 4}


@pytest.mark.parametrize("raw,name", [("integer", "int"), ("bigint", "bigint"), ("smallint", "smallint"),
    ("decimal(38,0)", "numeric"), ("double", "double precision"), ("real", "real"), ("varchar", "text"),
    ("varchar(10)", "text"), ("timestamp(6)", "timestamp"), ("timestamp(6) with time zone", "timestamptz"),
    ("date", "date"), ("boolean", "boolean")])
def test_trino_types(raw, name):
    from journeys.runner_io import trino_type

    assert trino_type(raw) == name


@pytest.mark.parametrize("raw,name", [("int", "int"), ("bigint", "bigint"), ("smallint", "smallint"),
    ("decimal(38,0)", "numeric"), ("double", "double precision"), ("float", "real"), ("string", "text"),
    ("timestamp", "timestamptz"), ("timestamp_ntz", "timestamp"), ("date", "date"), ("boolean", "boolean")])
def test_spark_types(raw, name):
    from journeys.runner_io import spark_type

    assert spark_type(raw) == name


def test_node_results_key_models_by_canonical_name_and_tests_by_node_name():
    from journeys.runner_io import node_results

    rr = {"results": [
        {"unique_id": "model.p.m_bad", "status": "error", "message": "boom", "relation_name": '"lake"."j_1"."m_bad"'},
        {"unique_id": "model.p.m_ok", "status": "success", "message": None, "relation_name": '"lake"."j_1"."m_ok"'},
        {"unique_id": "test.p.unique_m_ok_id.abc123", "status": "fail", "message": "Got 1 result"},
    ]}
    manifest = {"nodes": {"test.p.unique_m_ok_id.abc123": {"name": "unique_m_ok_id"}}}
    assert node_results(rr, manifest, "j_1") == {
        "public.m_bad": {"status": "error", "message": "boom"},
        "public.m_ok": {"status": "success", "message": None},
        "test:unique_m_ok_id": {"status": "fail", "message": "Got 1 result"},
    }


def test_an_expected_answer_key_compares_only_the_tables_it_lists(tmp_path):
    from journeys.compare import Table
    from journeys.runner_io import LocalRunnerIO
    from journeys.subjects import Subject

    s = Subject(id="duckdb.local", adapter="dbt-duckdb", label="d")
    io = LocalRunnerIO(s, s, str(tmp_path), str(tmp_path), str(tmp_path), work_dir=str(tmp_path))
    io.load_reference_snapshot({"public.datediff": {"columns": ["d"], "types": {"d": "int"}, "rows": [{"d": "366"}]}},
                               only_listed=True)
    io._db = "j_1"
    io._built = {"public.datediff": "j_1.datediff", "public.raw_dates": "j_1.raw_dates"}
    io._table = lambda subj, run, rel, cons=None: Table(columns=["d"], types={"d": "int"}, rows=[{"d": "365"}])
    out = io.compare_outputs(s)
    assert set(out) == {"public.datediff"}
    assert out["public.datediff"]["equal"] is False


def test_trino_text_timestamps_in_utc_read_as_offsets():
    from journeys.runner_io import trino_value

    assert trino_value("2024-03-10 07:30:00.000000 UTC", "timestamptz") == "2024-03-10 07:30:00.000000+00:00"
    assert trino_value("2024-03-10 07:30:00.000000", "timestamp") == "2024-03-10 07:30:00.000000"
    assert trino_value(None, "timestamptz") == "None"


def test_an_empty_clickhouse_table_keeps_its_columns():
    from journeys.runner_io import ch_columns

    class Res:
        column_names, column_types, result_rows = (), (), []

    described = [("compared", "String"), ("actual", "Nullable(String)")]
    assert ch_columns(Res(), lambda: described) == (["compared", "actual"], {"compared": "text", "actual": "text"})


def test_node_results_read_unit_tests_as_tests():
    from journeys.runner_io import node_results

    rr = {"results": [{"unique_id": "unit_test.p.order_value.doubles_amount", "status": "pass", "message": None}]}
    assert node_results(rr, {"nodes": {}, "unit_tests": {}}, "j_1") == {
        "test:doubles_amount": {"status": "pass", "message": None}}


def test_a_failing_steps_last_lines_are_kept():
    from journeys.runner_io import output_tail

    out = "\n".join(f"line {i}" for i in range(60)) + "\n\n"
    assert output_tail(out) == [f"line {i}" for i in range(20, 60)]


def test_a_dbt_images_v2_finds_its_drivers_beside_it_and_its_v1_has_none(tmp_path):
    """A dbt image has one dbt, /opt/dbt/bin/dbt. exec_step takes any binary not called `dbt` for v2: a v1 image
    has no drivers folder, so its environment is left alone."""
    from journeys.runner_io import dbt2_env, drivers_for

    assert drivers_for("/opt/dbt/bin/dbt") == "/opt/dbt-drivers"
    v1, v2 = tmp_path / "v1" / "dbt-drivers", tmp_path / "v2" / "dbt-drivers"
    v2.mkdir(parents=True)
    assert dbt2_env({"HOME": "/h"}, str(v1)) == {"HOME": "/h"}
    assert dbt2_env({"HOME": "/h"}, str(v2)) == {"HOME": "/h", "XDG_CACHE_HOME": str(v2)}
